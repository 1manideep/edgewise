"""The compare runner's HTTP side: the page's contract (docs/compare-runner.md). Origins, request checks,
the SSE stream and the JSON answer, the refusals, and a visitor who leaves mid-run.

The main paths run the real runner on the stand-in ``claude`` (runner_fake_claude.py); the edge cases use
a scripted runner so each answer is exact."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from starlette.testclient import TestClient

from edgewise.runner import FORMAT
from edgewise.runner.admission import Admission, DayLedger, UsageMeter
from edgewise.runner.app import Service, create_app
from edgewise.runner.catalog import Catalog
from edgewise.runner.config import RunnerConfig
from edgewise.runner.run import RunError
from tests.relay_support import free_port, wait_for
from tests.runner_support import (
    MODEL,
    FakeClaude,
    default_scripts,
    install_fake_claude,
    make_runner,
    pids_of,
    stream_from_recording,
    wait_gone,
)

SITE = "https://edgewise-relate.web.app"
QUESTION = "Which tickets is QRY-49 blocked by?"
FROM_SITE = {"Origin": SITE}


@pytest.fixture(scope="module")
def catalog(v2_built: Path) -> Catalog:
    return Catalog.for_store(v2_built)


class Scripted:
    """A runner whose run is written by the test."""

    def __init__(self, *, why: str | None = None, error: RunError | None = None) -> None:
        self.why = why
        self.error = error
        self.questions: list[str] = []

    def why_not_live(self) -> str | None:
        return self.why

    async def compare(self, run_id: str, question: str, emit: Any) -> dict[str, Any]:
        self.questions.append(question)
        await emit("side_start", {"side": "open", "startup_ms": 800, "model": MODEL})
        if self.error is not None:
            raise self.error
        await emit("side_done", {"side": "open", "data": {"steps": []}})
        return {"format": FORMAT, "run_id": run_id, "question": question, "sides": {}}


def _service(runner: Any, tmp_path: Path, **changes: Any) -> Service:
    cfg = RunnerConfig(state_dir=tmp_path / "state").with_(**changes)
    usage = UsageMeter(cfg.usage_path, cfg.usage_stop)
    return Service(cfg, runner, Admission(cfg, DayLedger(cfg.ledger_path), usage))


def _client(service: Service) -> TestClient:
    return TestClient(create_app(service))


def _frames(text: str) -> list[tuple[int, str, dict[str, Any]]]:
    out = []
    for block in text.split("\n\n"):
        lines = [ln for ln in block.splitlines() if ln and not ln.startswith(":")]
        if not lines:
            continue
        fields = dict(ln.split(": ", 1) for ln in lines)
        out.append((int(fields["id"]), fields["event"], json.loads(fields["data"])))
    return out


def _error(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["error"]["code"] == code
    assert body["error"]["message"]
    assert body["fallback"] == "example"
    return body


# Origins ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/api/compare/stream", "/api/compare/run", "/api/compare/status"])
def test_preflight_answers_the_site_only(tmp_path: Path, path: str) -> None:
    client = _client(_service(Scripted(), tmp_path))
    ok = client.options(path, headers={**FROM_SITE, "Access-Control-Request-Method": "POST"})
    assert ok.status_code == 204
    assert ok.headers["access-control-allow-origin"] == SITE
    assert ok.headers["access-control-allow-methods"] == "GET, POST, OPTIONS"
    assert ok.headers["access-control-allow-headers"] == "Content-Type"
    assert ok.headers["access-control-max-age"] == "600"
    for headers in ({"Origin": "https://evil.example"}, {}, {"Origin": "http://edgewise-relate.web.app"}):
        refused = client.options(path, headers=headers)
        assert refused.status_code == 403
        assert "access-control-allow-origin" not in refused.headers


def test_a_custom_domain_is_answered_once_it_is_added(tmp_path: Path) -> None:
    custom = "https://edgewise.example.org"
    client = _client(_service(Scripted(), tmp_path, allowed_origins=(SITE, custom)))
    response = client.post("/api/compare/run", json={"question": QUESTION}, headers={"Origin": custom})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == custom


@pytest.mark.parametrize("path", ["/api/compare/stream", "/api/compare/run"])
@pytest.mark.parametrize("origin", [None, "https://evil.example", "null"])
def test_a_post_from_anywhere_else_is_refused_before_anything_runs(
    tmp_path: Path, path: str, origin: str | None
) -> None:
    runner = Scripted()
    service = _service(runner, tmp_path)
    headers = {"Origin": origin} if origin else {}
    response = _client(service).post(path, json={"question": QUESTION}, headers=headers)
    _error(response, 403, "origin_refused")
    assert "access-control-allow-origin" not in response.headers
    assert runner.questions == []
    assert not service.cfg.ledger_path.exists()


# Request checks -------------------------------------------------------------------------------------


def _chunks(data: bytes) -> Iterator[bytes]:
    for i in range(0, len(data), 512):
        yield data[i : i + 512]


@pytest.mark.parametrize(
    ("send", "status", "code"),
    [
        ({"content": b'{"question": "x"}', "headers": {"Content-Type": "text/plain"}}, 415, "json_required"),
        (
            {"content": b"q=Who", "headers": {"Content-Type": "application/x-www-form-urlencoded"}},
            415,
            "json_required",
        ),
        ({"json": {"question": "x" * 3000}}, 413, "too_large"),
        (
            {
                "content": _chunks(b'{"question": "' + b"x" * 3000 + b'"}'),
                "headers": {"Content-Type": "application/json"},
            },
            413,
            "too_large",
        ),
        ({"content": b"{", "headers": {"Content-Type": "application/json"}}, 400, "bad_json"),
        ({"content": b"[]", "headers": {"Content-Type": "application/json"}}, 400, "bad_json"),
        ({"json": {"question": QUESTION, "model": "claude-opus"}}, 422, "bad_field"),
        ({"json": {"question": 49}}, 422, "bad_question"),
        ({"json": {}}, 422, "bad_question"),
        ({"json": {"question": "  ok  "}}, 422, "bad_question"),
        ({"json": {"question": "x" * 301}}, 422, "bad_question"),
        ({"json": {"question": "Who is ‮blocked?"}}, 422, "bad_question"),
        ({"json": {"question": "Who\u0000 is blocked?"}}, 422, "bad_question"),
        ({"json": {"question": "Who​ is blocked?"}}, 422, "bad_question"),
    ],
)
def test_a_request_that_is_not_one_plain_question_is_refused(
    tmp_path: Path, send: dict[str, Any], status: int, code: str
) -> None:
    runner = Scripted()
    client = _client(_service(runner, tmp_path))
    send = dict(send)
    headers = {**FROM_SITE, **send.pop("headers", {})}
    response = client.post("/api/compare/stream", headers=headers, **send)
    _error(response, status, code)
    assert response.headers["access-control-allow-origin"] == SITE
    assert runner.questions == []


def test_a_question_is_kept_as_plain_words(tmp_path: Path) -> None:
    runner = Scripted()
    client = _client(_service(runner, tmp_path))
    question = "  Which tickets\n\tis QRY-49   blocked by? Ünïcode is fine.  "
    response = client.post("/api/compare/run", json={"question": question}, headers=FROM_SITE)
    assert response.status_code == 200
    assert runner.questions == ["Which tickets is QRY-49 blocked by? Ünïcode is fine."]


# The stream and the JSON answer, on the real runner ------------------------------------------------


def _live(tmp_path: Path, catalog: Catalog, **changes: Any) -> tuple[Service, FakeClaude]:
    fake = install_fake_claude(tmp_path / "fake")
    default_scripts(fake)
    runner = make_runner(tmp_path, fake, catalog, **changes)
    cfg = runner.cfg
    usage = UsageMeter(cfg.usage_path, cfg.usage_stop)
    runner.usage = usage
    return Service(cfg, runner, Admission(cfg, DayLedger(cfg.ledger_path), usage)), fake


def test_the_stream_plays_a_whole_run(tmp_path: Path, catalog: Catalog) -> None:
    service, fake = _live(tmp_path, catalog)
    client = _client(service)
    response = client.post("/api/compare/stream", json={"question": f"  {QUESTION} "}, headers=FROM_SITE)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-store, no-transform"  # Caddy must not gzip the frames
    assert response.headers["x-accel-buffering"] == "no"
    assert response.headers["access-control-allow-origin"] == SITE
    assert "X-Compare-Run" in response.headers["access-control-expose-headers"]
    frames = _frames(response.text)
    ids = [f[0] for f in frames]
    assert ids == list(range(len(frames)))

    (_, first, accepted), (_, last, result) = frames[0], frames[-1]
    assert first == "accepted"
    assert accepted["run_id"] == response.headers["x-compare-run"]
    assert accepted["format"] == FORMAT
    assert accepted["question"] == QUESTION  # as it will run: trimmed
    assert accepted["model"] == MODEL
    assert accepted["timeout_seconds"] == 90
    assert accepted["sides"] == {
        "open": {"link": "Relate\u2019s own MCP server, the whole store"},
        "scoped": {"link": "Edgewise, the brief comes with the question"},
    }
    assert last == "result"
    assert result["format"] == FORMAT
    assert result["run_id"] == accepted["run_id"]
    assert result["live"] is True
    assert result["sides"]["open"]["totals"]["private_ids"] == ["Ticket:LDR-13"]
    assert result["sides"]["scoped"]["totals"]["private"] == 0

    middle = frames[1:-1]
    assert {f[1] for f in middle} == {"side_start", "step", "side_done"}
    for side in ("open", "scoped"):
        mine = [(e, d) for _, e, d in middle if d["side"] == side]
        assert mine[0][0] == "side_start"
        assert mine[-1][0] == "side_done"
        assert mine[-1][1]["data"] == result["sides"][side]
        steps = [d for e, d in mine if e == "step"]
        assert len(steps) == len(result["sides"][side]["steps"])

    status = client.get("/api/compare/status", headers=FROM_SITE).json()
    assert (status["running"], status["yours_left_today"], status["runs_left_today"]) == (0, 4, 59)
    assert wait_gone(pids_of(fake)) == []


def test_the_json_endpoint_answers_with_the_whole_result(tmp_path: Path, catalog: Catalog) -> None:
    service, _fake = _live(tmp_path, catalog)
    response = _client(service).post("/api/compare/run", json={"question": QUESTION}, headers=FROM_SITE)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["access-control-allow-origin"] == SITE
    result = response.json()
    assert result["run_id"] == response.headers["x-compare-run"]
    assert result["format"] == FORMAT
    assert set(result) == {"format", "label", "live", "run_id", "started_at", "question", "model", "sides"}
    for side in result["sides"].values():
        assert set(side) == {"model", "link", "steps", "totals", "answer", "source", "startup_ms"}
        assert {"tokens_in", "tokens_out", "tool_calls", "ms", "private", "private_ids"} <= set(
            side["totals"]
        )


def test_a_live_run_that_fails_streams_an_error_with_the_fallback(tmp_path: Path, catalog: Catalog) -> None:
    service, fake = _live(tmp_path, catalog, max_turns=2)
    client = _client(service)
    frames = _frames(client.post("/api/compare/stream", json={"question": QUESTION}, headers=FROM_SITE).text)
    name, error = frames[-1][1:]
    assert name == "error"
    assert error == {
        "code": "step_cap",
        "message": "Claude took more than 2 turns.",
        "status": 502,
        "fallback": "example",
    }
    response = client.post("/api/compare/run", json={"question": QUESTION}, headers=FROM_SITE)
    _error(response, 502, "step_cap")
    assert wait_gone(pids_of(fake)) == []


# Refusals and errors, scripted ---------------------------------------------------------------------


def test_a_failed_run_carries_its_retry(tmp_path: Path) -> None:
    error = RunError("usage_limit", "The subscription's usage limit is reached.", retry_after=120)
    client = _client(_service(Scripted(error=error), tmp_path, per_visitor_per_day=5))
    frames = _frames(client.post("/api/compare/stream", json={"question": QUESTION}, headers=FROM_SITE).text)
    assert [f[1] for f in frames] == ["accepted", "side_start", "error"]
    assert frames[-1][2] == {
        "code": "usage_limit",
        "message": "The subscription's usage limit is reached.",
        "status": 503,
        "fallback": "example",
        "retry_after": 120,
    }
    response = client.post("/api/compare/run", json={"question": QUESTION}, headers=FROM_SITE)
    body = _error(response, 503, "usage_limit")
    assert body["retry_after"] == 120
    assert response.headers["retry-after"] == "120"


def test_a_crash_in_the_runner_is_a_plain_error(tmp_path: Path) -> None:
    class Broken(Scripted):
        async def compare(self, run_id: str, question: str, emit: Any) -> dict[str, Any]:
            raise ZeroDivisionError

    client = _client(_service(Broken(), tmp_path))
    frames = _frames(client.post("/api/compare/stream", json={"question": QUESTION}, headers=FROM_SITE).text)
    assert frames[-1][1:] == (
        "error",
        {"code": "run_failed", "message": "The live run failed.", "status": 502, "fallback": "example"},
    )
    status = client.get("/api/compare/status", headers=FROM_SITE).json()
    assert status["running"] == 0  # released, whatever happened


def test_refusals_come_as_json_before_any_stream(tmp_path: Path) -> None:
    client = _client(_service(Scripted(), tmp_path, per_visitor_per_day=1))
    assert (
        client.post("/api/compare/stream", json={"question": QUESTION}, headers=FROM_SITE).status_code == 200
    )
    response = client.post("/api/compare/stream", json={"question": QUESTION}, headers=FROM_SITE)
    body = _error(response, 429, "visitor_daily_cap")
    assert int(response.headers["retry-after"]) == body["retry_after"] > 0
    assert response.headers["access-control-allow-origin"] == SITE


def test_a_server_that_is_not_live_says_so(tmp_path: Path) -> None:
    runner = Scripted(why="Claude Code is not signed in on the server.")
    service = _service(runner, tmp_path)
    client = _client(service)
    response = client.post("/api/compare/stream", json={"question": QUESTION}, headers=FROM_SITE)
    body = _error(response, 503, "not_live")
    assert body["error"]["message"] == "Claude Code is not signed in on the server."
    assert response.headers["retry-after"] == "300"
    assert not service.cfg.ledger_path.exists()  # nothing counted
    status = client.get("/api/compare/status", headers=FROM_SITE).json()
    assert (status["live"], status["open"], status["why"]) == (False, False, runner.why)


def test_a_run_that_never_started_claude_code_is_not_counted(tmp_path: Path) -> None:
    error = RunError("not_live", "The Edgewise grant could not be issued.", spent=False)
    client = _client(_service(Scripted(error=error), tmp_path, per_visitor_per_day=1))
    for path in ("/api/compare/stream", "/api/compare/run", "/api/compare/run"):
        client.post(path, json={"question": QUESTION}, headers=FROM_SITE)
    assert client.get("/api/compare/status", headers=FROM_SITE).json()["yours_left_today"] == 1


def test_visitors_are_told_apart_by_the_address_the_proxy_saw(tmp_path: Path) -> None:
    client = _client(_service(Scripted(), tmp_path, per_visitor_per_day=1, max_concurrent=2))

    def ask(forwarded: str) -> int:
        headers = {**FROM_SITE, "X-Forwarded-For": forwarded}
        return client.post("/api/compare/run", json={"question": QUESTION}, headers=headers).status_code

    assert ask("203.0.113.5") == 200
    assert ask("10.9.9.9, 203.0.113.5") == 429  # what a visitor writes on the left is not trusted
    assert ask("198.51.100.7") == 200


def test_status_and_health(tmp_path: Path) -> None:
    client = _client(_service(Scripted(), tmp_path))
    status = client.get("/api/compare/status", headers=FROM_SITE)
    assert status.status_code == 200
    assert status.headers["access-control-allow-origin"] == SITE
    assert status.headers["cache-control"] == "no-store"
    assert status.json() == {
        "live": True,
        "format": FORMAT,
        "model": MODEL,
        "timeout_seconds": 90,
        "question_chars": [3, 300],
        "running": 0,
        "max_concurrent": 1,
        "runs_left_today": 60,
        "resting_for": 0,
        "yours_left_today": 5,
        "yours_running": False,
        "open": True,
    }
    other = client.get("/api/compare/status", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in other.headers
    health = client.get("/api/compare/health")
    assert health.json() == {"ok": True, "live": True}
    assert client.post("/api/compare/health").status_code == 405
    assert client.get("/api/compare/stream").status_code == 405


# A visitor who leaves --------------------------------------------------------------------------------


class Served:
    def __init__(self, service: Service) -> None:
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        config = uvicorn.Config(
            create_app(service),
            host="127.0.0.1",
            port=self.port,
            log_level="warning",
            lifespan="on",
            timeout_graceful_shutdown=1,
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> Served:
        self.thread.start()
        wait_for(lambda: self.server.started, what="the runner app to start")
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.should_exit = True
        self.thread.join(10)


def test_a_visitor_who_leaves_stops_both_sides(tmp_path: Path, catalog: Catalog) -> None:
    service, fake = _live(tmp_path, catalog, keepalive_seconds=0.2)
    for side in ("open", "scoped"):
        fake.script(side, [*stream_from_recording(side)[:2], {"_sleep": 30}])
    seen: list[str] = []
    with Served(service) as served, httpx.Client(timeout=10) as http:
        url = f"{served.url}/api/compare/stream"
        with http.stream("POST", url, json={"question": QUESTION}, headers=FROM_SITE) as response:
            assert response.status_code == 200
            for line in response.iter_lines():
                seen.append(line)
                if sum(1 for s in seen if s == "event: side_start") == 2 and ": still here" in seen:
                    break
        # The connection is closed: the run must stop, its processes and folders with it.
        # Two sides, and the child standing for the open side's server (the other side has none).
        wait_for(lambda: len(pids_of(fake)) == 3, what="both sides to have started")
        assert wait_gone(pids_of(fake), 10) == []
        wait_for(lambda: not service.admission.running, what="the run to be released")
        wait_for(lambda: not any(service.cfg.runs_dir.iterdir()), what="the run folders to go")
