"""The race server over HTTP: refusals, the stream, receipts, leaving mid-race, and what must stay secret."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.testclient import TestClient

from edgewise.race import RaceConfig, RaceService, SideBudget, create_race_app
from edgewise.race.limits import Refusal
from tests.test_race_fakeapi import FakeApi, FakeTurn
from tests.test_race_harness import QUESTION, make_service, notes_folder, of, parse_sse

ANSWER = "ATL-1 is the ticket."
JSON = {"content-type": "application/json"}


def quick_api() -> FakeApi:
    return FakeApi(
        folder=[
            FakeTurn(tools=[("grep", {"pattern": "export"})], input_tokens=500, output_tokens=20),
            FakeTurn(text=ANSWER, input_tokens=60, cache_read=500, output_tokens=15),
        ],
        edgewise=[FakeTurn(text=ANSWER, input_tokens=120, output_tokens=15)],
    )


def cfg(**kw: Any) -> RaceConfig:
    return RaceConfig(keepalive_seconds=5.0, **kw)


def post(client: TestClient, body: Any, headers: dict[str, str] | None = None) -> Any:
    return client.post("/run", content=json.dumps(body), headers={**JSON, **(headers or {})})


def streamed(
    client: TestClient, body: Any, headers: dict[str, str] | None = None
) -> tuple[Any, list[dict[str, Any]]]:
    with client.stream("POST", "/run", content=json.dumps(body), headers={**JSON, **(headers or {})}) as r:
        text = "".join(r.iter_text())
    return r, [{**e, "event": n} for n, e in parse_sse(text)]


def test_a_race_streams_and_leaves_a_receipt(tmp_path: Path) -> None:
    service = make_service(tmp_path, quick_api(), config=cfg())
    with TestClient(create_race_app(service)) as client:
        r, events = streamed(client, {"question": QUESTION})
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert r.headers["cache-control"] == "no-store"
        assert next(e["event"] for e in events) == "start"
        assert events[-1]["event"] == "race_done"
        assert {e["side"] for e in of(events, "done")} == {"folder", "edgewise"}
        race_id = r.headers["x-race-id"]
        assert events[0]["race"] == race_id
        receipt = client.get(f"/receipt/{race_id}")
        assert receipt.status_code == 200
        assert "attachment" in receipt.headers["content-disposition"]
        assert receipt.json()["events"][-1]["seq"] == events[-1]["seq"]
        assert client.get("/receipt/nothing").status_code == 404
        status = client.get("/status").json()
        assert status["open"] is True
        assert status["running"] == 0
        assert status["remaining_usd"] < status["daily_usd"]
        assert "testclient" not in json.dumps(status)


def test_bad_requests_are_refused_before_anything_runs(tmp_path: Path) -> None:
    api = quick_api()
    service = make_service(tmp_path, api, config=cfg())
    with TestClient(create_race_app(service)) as client:
        assert client.post("/run", content=b'{"question": "hello there"}').status_code == 415
        assert client.post("/run", content=b"{", headers=JSON).status_code == 400
        assert client.post("/run", content=b"[1]", headers=JSON).status_code == 400
        assert client.post("/run", content=b"x" * 20_000, headers=JSON).status_code == 413

        def chunks() -> Any:  # no Content-Length: a chunked body is cut at the limit all the same
            for _ in range(5):
                yield b"x" * 5_000

        assert client.post("/run", content=chunks(), headers=JSON).status_code == 413
        for question in (5, "", "hi", "q" * 2001):
            assert post(client, {"question": question}).status_code == 422
        assert post(client, {"question": QUESTION, "mode": "unfair"}).status_code == 422
        missing = post(client, {"question": QUESTION, "dataset": "nope"})
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "no_such_data"
        assert client.get("/run").status_code == 405
    assert api.requests == []
    assert not service.admission.running
    assert service.admission.ledger.snapshot() == (
        0.0,
        0,
    )  # none of it counted against the day or the address


def test_the_per_address_limit_answers_with_a_replay_fallback(tmp_path: Path) -> None:
    service = make_service(tmp_path, quick_api_many(), config=cfg(per_ip_per_day=1))
    with TestClient(create_race_app(service)) as client:
        assert streamed(client, {"question": QUESTION})[0].status_code == 200
        refused = post(client, {"question": QUESTION})
        assert refused.status_code == 429
        body = refused.json()
        assert body["error"]["code"] == "per_address_limit"
        assert body["fallback"] == "replay"
        assert int(refused.headers["retry-after"]) == body["retry_after"] > 0
        # The passcode lifts only the per-address limit.
    with_code = make_service(tmp_path, quick_api_many(), config=cfg(per_ip_per_day=1, passcode="judges"))
    with TestClient(create_race_app(with_code)) as client:
        for _ in range(2):
            assert (
                streamed(client, {"question": QUESTION}, {"x-race-passcode": "judges"})[0].status_code == 200
            )
        wrong = streamed(client, {"question": QUESTION}, {"x-race-passcode": "guess"})[0]
        assert wrong.status_code == 429


def quick_api_many(n: int = 4) -> FakeApi:
    one = quick_api()
    return FakeApi(folder=one.scripts["folder"] * n, edgewise=one.scripts["edgewise"] * n)


def test_busy_and_daily_cap_refuse_with_503(tmp_path: Path) -> None:
    config = cfg(max_concurrent=1, daily_usd=1.0, budget=SideBudget(max_dollars=0.4), per_ip_per_day=99)
    service = make_service(tmp_path, quick_api_many(), config=config)
    held = service.admission.try_admit("held", "192.0.2.1")
    assert not isinstance(held, Refusal)
    with TestClient(create_race_app(service)) as client:
        busy = post(client, {"question": QUESTION})
        assert busy.status_code == 503
        assert busy.json()["error"]["code"] == "busy"
        service.admission.finish(held, 0.5)  # the day has now spent 0.5 of 1.0; one race may take 0.8
        capped = post(client, {"question": QUESTION}, {"x-race-passcode": "anything"})
        assert capped.status_code == 503
        assert capped.json()["error"]["code"] == "daily_cap"
        assert capped.json()["fallback"] == "replay"
        assert client.get("/status").json()["open"] is False


def test_forwarded_addresses_are_read_from_the_trusted_end(tmp_path: Path) -> None:
    config = cfg(per_ip_per_day=1, trust_forwarded=True)
    service = make_service(tmp_path, quick_api_many(), config=config)
    with TestClient(create_race_app(service)) as client:
        first = {"x-forwarded-for": "6.6.6.6, 203.0.113.50"}
        assert streamed(client, {"question": QUESTION}, first)[0].status_code == 200
        # A visitor who forges a new first hop is still the same visitor to the proxy that appended the last.
        forged = {"x-forwarded-for": "7.7.7.7, 203.0.113.50"}
        assert post(client, {"question": QUESTION}, forged).status_code == 429
        other = {"x-forwarded-for": "6.6.6.6, 203.0.113.51"}
        assert streamed(client, {"question": QUESTION}, other)[0].status_code == 200
    plain = make_service(tmp_path, quick_api_many(), config=cfg(per_ip_per_day=1))
    with TestClient(create_race_app(plain)) as client:
        assert streamed(client, {"question": QUESTION}, {"x-forwarded-for": "1.1.1.1"})[0].status_code == 200
        assert post(client, {"question": QUESTION}, {"x-forwarded-for": "2.2.2.2"}).status_code == 429


def test_a_server_without_credentials_says_so_and_keeps_every_count(tmp_path: Path) -> None:
    def no_client() -> Any:
        raise RuntimeError("no credentials")

    from edgewise.race import StaticBackend
    from tests.test_race_harness import brief

    service = RaceService(cfg(), StaticBackend(notes_folder(tmp_path), brief), client_factory=no_client)
    with TestClient(create_race_app(service)) as client:
        r = post(client, {"question": QUESTION})
        assert r.status_code == 503
        assert r.json()["error"]["code"] == "no_model_access"
        assert r.json()["fallback"] == "replay"
    assert service.admission.ledger.snapshot() == (0.0, 0)


def test_the_app_mounts_under_a_prefix(tmp_path: Path) -> None:
    service = make_service(tmp_path, quick_api(), config=cfg())
    parent = Starlette(routes=[Mount("/api/race", app=create_race_app(service))])
    with TestClient(parent) as client:
        assert client.get("/api/race/status").json()["model"] == "claude-sonnet-5-5"
        r = client.post("/api/race/run", content=json.dumps({"question": QUESTION}), headers=JSON)
        assert r.status_code == 200
        assert "event: race_done" in r.text


def test_the_visitor_leaving_stops_the_race_and_frees_the_slot(tmp_path: Path) -> None:
    api = FakeApi(
        folder=[FakeTurn(text="slow words " * 40, chunk_delay=0.05)],
        edgewise=[FakeTurn(text="slow words " * 40, chunk_delay=0.05)],
    )
    service = make_service(tmp_path, api, config=cfg())
    app = create_race_app(service)
    body = json.dumps({"question": QUESTION}).encode()

    async def go() -> None:
        sent = {"body": False}
        gone = asyncio.Event()

        async def receive() -> dict[str, Any]:
            if not sent["body"]:
                sent["body"] = True
                return {"type": "http.request", "body": body, "more_body": False}
            await gone.wait()
            return {"type": "http.disconnect"}

        chunks: list[bytes] = []
        held: list[Any] = []

        async def send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                if not held:
                    held.append(next(iter(service.races.values())))
                if len(chunks) >= 8:
                    gone.set()

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/run",
            "raw_path": b"/run",
            "query_string": b"",
            "root_path": "",
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
            "client": ("203.0.113.9", 5000),
            "server": ("test", 80),
        }
        await asyncio.wait_for(app(scope, receive, send), timeout=10)
        race = held[0]
        for _ in range(100):
            if not service.admission.running:
                break
            await asyncio.sleep(0.02)
        assert not service.admission.running
        assert race.cancelled
        assert len(chunks) < 60  # the stream was cut well before the answers finished
        record = next(iter(service.records._recent.values()))
        assert record["cancelled"] is True
        assert all(t.cancelled() for t in race._tasks.values())
        assert service.admission.ledger.snapshot()[0] > 0

    asyncio.run(go())


def test_the_key_and_the_question_never_reach_the_logs_the_events_or_the_receipt(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    secret_question = "What did Rosalind Franklin decide about the zebra budget?"
    api = FakeApi(folder=[FakeTurn(http_status=529)], edgewise=[FakeTurn(http_status=401)])
    service = make_service(tmp_path, api, config=cfg())
    caplog.set_level(logging.DEBUG)
    with TestClient(create_race_app(service)) as client:
        r, events = streamed(client, {"question": secret_question})
        receipt = client.get(f"/receipt/{r.headers['x-race-id']}").text
    everything = json.dumps(events) + receipt
    assert "sk-ant-test-not-a-real-key" not in everything
    # The SDK's own debug log (ANTHROPIC_LOG=debug) prints request bodies; the race's own lines are checked.
    ours = "\n".join(rec.getMessage() for rec in caplog.records if rec.name.startswith("edgewise"))
    assert ours
    assert "sk-ant-test-not-a-real-key" not in caplog.text
    assert "Franklin" not in ours
    assert "fake upstream says no" not in everything
    assert "upstream_auth" in everything
    assert any(rec.name == "edgewise.race" for rec in caplog.records)


def test_the_race_app_sits_beside_the_main_app_without_changing_its_paths(tmp_path: Path) -> None:
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route

    async def home(request: Any) -> PlainTextResponse:
        return PlainTextResponse(f"main app: {request.url.path}")

    main = Starlette(routes=[Route("/{path:path}", home)])
    service = make_service(tmp_path, quick_api(), config=cfg())
    both = Starlette(routes=[Mount("/api/race", app=create_race_app(service)), Mount("/", app=main)])
    with TestClient(both) as client:
        assert client.get("/v/abc/api/graph").text == "main app: /v/abc/api/graph"
        assert client.get("/").text == "main app: /"
        assert client.get("/api/race/status").json()["open"] is True
