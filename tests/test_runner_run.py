"""The compare runner end to end, on a stand-in ``claude`` (runner_fake_claude.py) playing streams made
from the dev recordings, and a stand-in for the brief (runner_support.RecordedBriefer, arm P's own):
both sides, what each process is given, that nothing carries over from one run to the next, that every
process and folder is gone when a run ends, however it ends, and that a brief that cannot be built
stops the run before anything starts."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import pytest

from edgewise import prebrief
from edgewise.bench.arm_attached import attach
from edgewise.bench.v2 import BASE_PROMPT
from edgewise.runner import FORMAT, run
from edgewise.runner.admission import UsageMeter
from edgewise.runner.attach import BriefError
from edgewise.runner.catalog import Catalog
from edgewise.runner.run import RunError, Runner
from tests.runner_support import (
    MODEL,
    OPEN_MS,
    RESETS_AT,
    TOKEN,
    Events,
    FakeClaude,
    RecordedBriefer,
    default_scripts,
    expected,
    install_fake_claude,
    make_runner,
    pids_of,
    recorded_brief,
    stream_from_recording,
    wait_gone,
)

QUESTION = "Which tickets is QRY-49 blocked by?"
ENV_KEYS = {
    "PATH",
    "HOME",
    "CLAUDE_CONFIG_DIR",
    "TMPDIR",
    "LANG",
    "DISABLE_AUTOUPDATER",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC",
    "DISABLE_ERROR_REPORTING",
    "MCP_TIMEOUT",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "CLAUDE_CODE_SUBAGENT_MODEL",
    "CLAUDE_CODE_OAUTH_TOKEN",
}
# Set by the wrapper's /bin/sh, the OS (macOS) or Python's locale coercion in the fake, not by the runner.
# test_runner_config.py holds env_for's own dict to exactly ENV_KEYS.
ADDED_ON_THE_WAY = {"SHLVL", "PWD", "OLDPWD", "_", "__CF_USER_TEXT_ENCODING", "LC_CTYPE"}


@pytest.fixture(scope="module")
def catalog(v2_built: Path) -> Catalog:
    return Catalog.for_store(v2_built)


@pytest.fixture
def fake(tmp_path: Path) -> FakeClaude:
    fake = install_fake_claude(tmp_path / "fake")
    default_scripts(fake)
    return fake


class OpenWaitsForScoped(Events):
    """Events that hold the open side's ``side_done`` until the scoped side's ``side_start`` has been sent.

    A runner that starts both sides together gets past the wait at once, however slow the machine is.
    A runner that runs one side after the other never does: the wait ends after ``patience`` seconds and
    ``open_finished_alone`` says so. Nothing here depends on how fast either side runs."""

    def __init__(self, patience: float = 15.0) -> None:
        super().__init__()
        self.patience = patience
        self.scoped_started = asyncio.Event()
        self.open_finished_alone = False

    async def __call__(self, name: str, data: dict[str, Any]) -> None:
        if (name, data.get("side")) == ("side_start", "scoped"):
            self.scoped_started.set()
        if (name, data.get("side")) == ("side_done", "open"):
            try:
                await asyncio.wait_for(self.scoped_started.wait(), self.patience)
            except TimeoutError:
                self.open_finished_alone = True
        await super().__call__(name, data)


def _compare(
    runner: Runner, question: str = QUESTION, run_id: str | None = None, events: Events | None = None
) -> tuple[dict, Events]:
    events = events if events is not None else Events()
    result = asyncio.run(runner.compare(run_id or uuid.uuid4().hex[:12], question, events))
    return result, events


def _fails(runner: Runner, question: str = QUESTION) -> tuple[RunError, Events, float]:
    events = Events()
    began = time.monotonic()
    with pytest.raises(RunError) as caught:
        asyncio.run(runner.compare("failing", question, events))
    return caught.value, events, time.monotonic() - began


def _clean(runner: Runner, fake: FakeClaude) -> None:
    """No process of the run is left, and no run folder."""
    assert wait_gone(pids_of(fake)) == []
    assert list(runner.cfg.runs_dir.iterdir()) == []


# Both sides --------------------------------------------------------------------------------------------


def test_both_sides_run_and_come_back_in_the_compare_format(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    runner = make_runner(tmp_path, fake, catalog)
    result, _events = _compare(runner, run_id="run-1")
    assert result["format"] == FORMAT == "edgewise-compare/1"
    assert (result["label"], result["live"], result["run_id"]) == ("Live run", True, "run-1")
    assert result["question"] == QUESTION
    assert result["model"] == MODEL
    assert set(result["sides"]) == {"open", "scoped"}
    for side in ("open", "scoped"):
        got, want = result["sides"][side], expected(side)
        assert got["totals"]["tokens_in"] == want.tokens_in
        assert got["totals"]["tokens_out"] == want.tokens_out
        assert got["totals"]["tool_calls"] == want.tool_calls
        assert got["answer"] == want.answer
        assert isinstance(got["startup_ms"], int)
        assert got["startup_ms"] >= 0
        assert sum(s["ms"] for s in got["steps"]) == got["totals"]["ms"]
    assert result["sides"]["open"]["totals"]["private_ids"] == ["Ticket:LDR-13"]
    assert result["sides"]["scoped"]["totals"]["private_ids"] == []
    brief = result["sides"]["scoped"]["steps"][0]
    assert (brief["name"], brief["pre"], brief["items"]) == ("brief", True, 4)  # the brief's own nodes
    json.dumps(result)  # plain JSON all the way down
    _clean(runner, fake)


def test_steps_are_sent_as_they_finish_then_the_whole_side(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    runner = make_runner(tmp_path, fake, catalog)
    result, events = _compare(runner, events=OpenWaitsForScoped())
    for side in ("open", "scoped"):
        names = events.names(side)
        assert names[0] == "side_start"
        assert names[-1] == "side_done"
        assert set(names[1:-1]) == {"step"}
        steps = [d for n, d in events.of(side) if n == "step"]
        assert [d["index"] for d in steps] == list(range(len(steps)))
        sent = [d["step"] for d in steps]
        final = result["sides"][side]["steps"]
        assert sent[:-1] == final[: len(sent) - 1]
        assert {k: v for k, v in sent[-1].items() if k != "ms"} == {
            k: v for k, v in final[len(sent) - 1].items() if k != "ms"
        }
        assert sent[-1]["ms"] <= final[len(sent) - 1]["ms"]
        start = events.of(side)[0][1]
        assert start["model"] == MODEL
        assert events.of(side)[-1][1]["data"] == result["sides"][side]
        # The side with Edgewise sends its attached brief first, right after it starts.
        first = (sent[0]["kind"], sent[0].get("pre"))
        assert first == (("tool", True) if side == "scoped" else ("model", None))
    # The two sides run at once: the scoped side starts before the open side is done. The events hold the
    # open side's end back until the scoped side has started, so a runner that ran them one after the
    # other fails here, and a loaded machine cannot.
    assert isinstance(events, OpenWaitsForScoped)
    assert not events.open_finished_alone
    order = [(n, d["side"]) for n, d in events]
    assert order.index(("side_start", "scoped")) < order.index(("side_done", "open"))


def test_a_side_waits_for_the_other_when_parallel_is_off(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    runner = make_runner(tmp_path, fake, catalog, parallel=False)
    _result, events = _compare(runner)
    order = [(n, d["side"]) for n, d in events]
    assert order.index(("side_done", "open")) < order.index(("side_start", "scoped"))
    _clean(runner, fake)


def test_time_on_the_clock_is_measured_where_the_steps_happen(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    default_scripts(fake, model_seconds=0.12, tool_seconds=0.08)
    runner = make_runner(tmp_path, fake, catalog)
    result, _ = _compare(runner)
    open_side = result["sides"]["open"]
    turns = [s for s in open_side["steps"] if s["kind"] == "model"]
    tools = [s for s in open_side["steps"] if s["kind"] == "tool"]
    assert all(s["ms"] >= 100 for s in turns)
    assert all(s["ms"] >= 60 for s in tools)
    assert open_side["totals"]["ms"] >= 4 * 120 + 3 * 80


# What each process is given ------------------------------------------------------------------------------


def test_each_side_is_a_fresh_claude_code_session(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The service's own environment holds things no side may see.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "an-api-key-that-must-not-travel")
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    monkeypatch.setenv("EDGEWISE_RUNNER_PARALLEL", "on")
    runner = make_runner(tmp_path, fake, catalog)
    _compare(runner, run_id="iso")
    runs = runner.cfg.runs_dir
    sessions = set()
    for side, servers, allowed in (("open", ["relate"], "mcp__relate"), ("scoped", [], None)):
        call = fake.call(side)
        argv, env = call["argv"], call["env"]
        root = runs / f"iso-{side}"

        # The flags, exactly.
        def after(flag: str, argv: list[str] = argv) -> str:
            return argv[argv.index(flag) + 1]

        assert argv[0] == "-p"
        assert after("--output-format") == "stream-json"
        assert {"--verbose", "--include-partial-messages", "--no-session-persistence", "--restricted"} <= set(
            argv
        )
        assert {"--strict-mcp-config", "--disable-slash-commands", "--no-chrome"} <= set(argv)
        assert after("--model") == MODEL
        assert after("--tools") == ""
        if allowed is None:  # no server and no tool: nothing to allow
            assert "--allowedTools" not in argv
        else:
            assert after("--allowedTools") == allowed
        assert after("--permission-mode") == "dontAsk"
        assert after("--permission-prompts") == "none"
        assert after("--system-prompt") == BASE_PROMPT
        assert after("--mcp-config") == str(root / "mcp.json")
        assert str(uuid.UUID(after("--session-id"))) == after("--session-id")
        sessions.add(after("--session-id"))
        for never in ("--continue", "-c", "--resume", "-r", "--fork-session", "--bare", "--safe-mode"):
            assert never not in argv
        assert not any("dangerously" in a for a in argv)
        assert QUESTION not in " ".join(argv)  # the question goes to stdin, where ps cannot see it
        assert recorded_brief().text not in " ".join(argv)  # and so does the brief

        # The environment, built from nothing: the token and the run's own folders.
        assert set(env) - ADDED_ON_THE_WAY == ENV_KEYS
        assert env["CLAUDE_CODE_OAUTH_TOKEN"] == TOKEN
        assert env["ANTHROPIC_MODEL"] == env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == MODEL  # Sonnet, even for opus
        assert env["CLAUDE_CODE_SUBAGENT_MODEL"] == MODEL
        assert env["HOME"] == str(root / "home")
        assert env["CLAUDE_CONFIG_DIR"] == str(root / "claude-config")
        assert env["TMPDIR"] == str(root / "tmp")
        assert Path(call["cwd"]).resolve() == (root / "work").resolve()
        assert call["at_start"] == {"home": [], "config": [], "tmp": [], "cwd": []}

        # Its servers, and only them: Relate's on the open side, none on the side with Edgewise.
        assert list(call["mcp_config"]["mcpServers"]) == servers
        assert call["pgid"] == call["pid"]  # its own process group, so stopping it stops its server
    assert len(sessions) == 2

    # What each side reads: the question; on the side with Edgewise, the brief after it, as arm P had it.
    assert fake.call("open")["stdin"] == QUESTION
    assert fake.call("scoped")["stdin"] == attach(QUESTION, [prebrief.block(recorded_brief().text)])
    assert fake.call("scoped")["stdin"] == recorded_brief().attached  # byte for byte arm P's message

    relate = fake.call("open")["mcp_config"]["mcpServers"]["relate"]
    assert relate["command"] == str(runner.cfg.relate)
    assert relate["args"] == [
        "serve",
        "--database",
        str(tmp_path / "stores" / "open.rl"),
        "--mcp",
        "stdio",
        "--read-only",
        "--safe",
    ]
    assert relate["env"] == {
        "HOME": str(runs / "iso-open" / "server-home"),
        "PATH": "/usr/bin:/bin",
        "DO_NOT_TRACK": "1",
    }

    # The brief: built once, off the event loop, under this run's own grant, on the crew's copy.
    briefer = runner.briefer
    assert isinstance(briefer, RecordedBriefer)
    (call,) = briefer.calls
    assert call["store"] == tmp_path / "stores" / "scoped.rl"
    assert call["home"] == runs / "iso-scoped" / "edgewise-home"
    assert call["grant"] == runs / "iso-scoped" / "edgewise-home" / "grants" / "crew.grant"
    assert call["grant_there"] is True
    assert call["question"] == QUESTION
    assert call["thread"] != threading.get_ident()
    _clean(runner, fake)


def test_the_open_side_is_launched_exactly_as_before(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    """The open side, held to the very command, environment, MCP config and stdin it had before the
    brief was attached on the other side: nothing about it changed."""
    runner = make_runner(tmp_path, fake, catalog)
    _compare(runner, run_id="same")
    call = fake.call("open")
    root = runner.cfg.runs_dir / "same-open"
    session = call["argv"][call["argv"].index("--session-id") + 1]
    assert call["argv"] == [
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--model",
        MODEL,
        "--session-id",
        session,
        "--no-session-persistence",
        "--restricted",
        "--mcp-config",
        str(root / "mcp.json"),
        "--strict-mcp-config",
        "--tools",
        "",
        "--allowedTools",
        "mcp__relate",
        "--permission-mode",
        "dontAsk",
        "--permission-prompts",
        "none",
        "--disable-slash-commands",
        "--no-chrome",
        "--system-prompt",
        BASE_PROMPT,
    ]
    env = {k: v for k, v in call["env"].items() if k not in ADDED_ON_THE_WAY}
    assert env == {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(root / "home"),
        "CLAUDE_CONFIG_DIR": str(root / "claude-config"),
        "TMPDIR": str(root / "tmp"),
        "LANG": "C.UTF-8",
        "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_ERROR_REPORTING": "1",
        "MCP_TIMEOUT": "60000",
        "ANTHROPIC_MODEL": MODEL,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": MODEL,
        "CLAUDE_CODE_SUBAGENT_MODEL": MODEL,
        "CLAUDE_CODE_OAUTH_TOKEN": TOKEN,
    }
    assert call["mcp_config"] == {
        "mcpServers": {
            "relate": {
                "type": "stdio",
                "command": str(runner.cfg.relate),
                "args": [
                    "serve",
                    "--database",
                    str(tmp_path / "stores" / "open.rl"),
                    "--mcp",
                    "stdio",
                    "--read-only",
                    "--safe",
                ],
                "env": {"HOME": str(root / "server-home"), "PATH": "/usr/bin:/bin", "DO_NOT_TRACK": "1"},
            }
        }
    }
    assert call["stdin"] == QUESTION
    assert call["server_pid"] is not None  # its server started, as before
    _clean(runner, fake)


def test_the_scoped_clock_counts_the_brief(tmp_path: Path, fake: FakeClaude, catalog: Catalog) -> None:
    """The side's time is the brief's (170 ms in arm P's d27) and then the session's; opening Edgewise is
    startup, beside starting Claude Code."""
    default_scripts(fake, model_seconds=0.12)
    runner = make_runner(tmp_path, fake, catalog)
    result, events = _compare(runner)
    scoped = result["sides"]["scoped"]
    brief, turn = scoped["steps"]
    assert brief["ms"] == recorded_brief().ms == 170
    assert turn["ms"] >= 100
    assert scoped["totals"]["ms"] == brief["ms"] + turn["ms"]
    assert scoped["totals"]["tool_calls"] == 0
    assert scoped["totals"]["tokens_in"] == 391  # the question and the brief, as the model read them
    assert scoped["startup_ms"] >= OPEN_MS
    start = next(d for n, d in events.of("scoped") if n == "side_start")
    assert start["startup_ms"] == scoped["startup_ms"]
    _clean(runner, fake)


def test_append_mode_and_an_effort_are_passed_when_set(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    runner = make_runner(tmp_path, fake, catalog, prompt_mode="append", effort="high")
    _compare(runner)
    for side in ("open", "scoped"):
        argv = fake.call(side)["argv"]
        assert "--system-prompt" not in argv
        assert argv[argv.index("--append-system-prompt") + 1] == BASE_PROMPT
        assert argv[argv.index("--effort") + 1] == "high"


def test_nothing_carries_over_from_one_run_to_the_next(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    runner = make_runner(tmp_path, fake, catalog)
    _compare(runner, run_id="first")
    first = {c["side"]: c for c in fake.calls()}
    assert not (runner.cfg.runs_dir / "first-open").exists()
    fake.clear_calls()
    _compare(runner, "Which tickets block QRY-49?", run_id="second")
    second = {c["side"]: c for c in fake.calls()}
    for side in ("open", "scoped"):
        a, b = first[side], second[side]
        # The fake wrote state into HOME, the config folder, TMPDIR and cwd during the first run.
        assert b["at_start"] == {"home": [], "config": [], "tmp": [], "cwd": []}
        assert a["env"]["HOME"] != b["env"]["HOME"]
        assert a["cwd"] != b["cwd"]
        session = "--session-id"
        assert a["argv"][a["argv"].index(session) + 1] != b["argv"][b["argv"].index(session) + 1]
    assert second["open"]["stdin"] == "Which tickets block QRY-49?"
    assert second["scoped"]["stdin"] == attach(
        "Which tickets block QRY-49?", [prebrief.block(recorded_brief().text)]
    )  # the second question's own brief (the stand-in hands back the recorded one), nothing of the first
    briefer = runner.briefer
    assert isinstance(briefer, RecordedBriefer)
    assert [c["home"] for c in briefer.calls] == [
        runner.cfg.runs_dir / "first-scoped" / "edgewise-home",
        runner.cfg.runs_dir / "second-scoped" / "edgewise-home",
    ]
    _clean(runner, fake)


def test_every_process_stops_with_its_server_when_a_run_ends(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    runner = make_runner(tmp_path, fake, catalog)
    _compare(runner)
    # Two sides, and the child standing for the open side's MCP server (the side with Edgewise has none).
    assert len(pids_of(fake)) == 3
    assert fake.call("scoped")["server_pid"] is None
    _clean(runner, fake)


def test_the_log_never_holds_the_question_the_answer_or_the_token(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog, caplog: pytest.LogCaptureFixture
) -> None:
    runner = make_runner(tmp_path, fake, catalog)
    with caplog.at_level(logging.DEBUG, logger="edgewise.runner"):
        result, _ = _compare(runner)
    text = caplog.text
    assert "ok: open" in text
    for secret in (QUESTION, TOKEN, result["sides"]["open"]["answer"][:40], recorded_brief().text[:40]):
        assert secret not in text


# However it ends ---------------------------------------------------------------------------------------


def _slow(side: str) -> list[dict[str, Any]]:
    return [*stream_from_recording(side)[:2], {"_sleep": 30}]


def test_a_run_past_its_timeout_is_stopped_and_cleaned_up(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    fake.script("open", _slow("open"))
    runner = make_runner(tmp_path, fake, catalog, timeout_seconds=1.0)
    error, events, took = _fails(runner)
    assert (error.code, error.status) == ("timeout", 504)
    assert error.spent is True
    assert took < 6
    assert "side_done" in events.names("scoped")  # the quick side finished before the cut
    _clean(runner, fake)


def test_a_side_that_ignores_sigterm_is_killed(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run, "STOP_GRACE", 0.3)
    fake.script("open", [stream_from_recording("open")[0], {"_ignore_term": True}, {"_sleep": 30}])
    runner = make_runner(tmp_path, fake, catalog, timeout_seconds=0.8)
    error, _events, took = _fails(runner)
    assert error.code == "timeout"
    assert took < 6
    _clean(runner, fake)


def test_a_usage_limit_stops_both_sides_and_rests_the_runner(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    rejected = {
        "type": "rate_limit_event",
        "rate_limit_info": {"status": "rejected", "rateLimitType": "five_hour", "resetsAt": RESETS_AT},
        "session_id": "",
    }
    fake.script("scoped", [stream_from_recording("scoped")[0], rejected, {"_sleep": 30}])
    fake.script("open", _slow("open"))
    usage = UsageMeter(tmp_path / "usage.json", 0.85)
    runner = make_runner(tmp_path, fake, catalog, usage=usage)
    error, _events, took = _fails(runner)
    assert (error.code, error.status) == ("usage_limit", 503)
    assert error.retry_after is not None
    assert error.retry_after > 0
    assert usage.blocked_for() > 0
    assert took < 6  # the open side was stopped, not waited for
    _clean(runner, fake)


def test_a_window_near_full_is_noted_for_the_next_admission(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    lines = stream_from_recording("open")
    lines[1]["rate_limit_info"]["unifiedWindows"]["five_hour"]["utilization"] = 0.9
    fake.script("open", lines)
    usage = UsageMeter(tmp_path / "usage.json", 0.85)
    runner = make_runner(tmp_path, fake, catalog, usage=usage)
    _compare(runner)  # this run finishes: the guard stops the next one
    assert usage.blocked_for() > 0


@pytest.mark.parametrize(
    ("script", "code", "status"),
    [
        (
            [
                {
                    "type": "result",
                    "subtype": "success",
                    "is_error": True,
                    "result": "Invalid API key · Please run /login",
                }
            ],
            "not_signed_in",
            503,
        ),
        (
            [{"_stderr": "Error: OAuth token has expired. Please run /login"}, {"_exit": 1}],
            "not_signed_in",
            503,
        ),
        ([{"_exit": 3}], "run_failed", 502),
        ([{"_stderr": "Segmentation fault"}, {"_exit": 139}], "run_failed", 502),
    ],
)
def test_a_side_that_cannot_finish_says_why(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog, script: list[dict[str, Any]], code: str, status: int
) -> None:
    fake.script("scoped", [stream_from_recording("scoped")[0], *script])
    runner = make_runner(tmp_path, fake, catalog)
    error, _events, _took = _fails(runner)
    assert (error.code, error.status) == (code, status)
    _clean(runner, fake)


def test_a_server_that_did_not_start(tmp_path: Path, fake: FakeClaude, catalog: Catalog) -> None:
    init = stream_from_recording("open")[0]
    init["mcp_servers"] = [{"name": "relate", "status": "failed"}]
    fake.script("open", [init, {"_sleep": 30}])
    runner = make_runner(tmp_path, fake, catalog)
    error, events, took = _fails(runner)
    assert (error.code, error.status) == ("tools_down", 503)
    assert took < 6
    assert events.names("open")[-1] == "side_done"
    _clean(runner, fake)


def test_too_many_turns_stop_the_side(tmp_path: Path, fake: FakeClaude, catalog: Catalog) -> None:
    runner = make_runner(tmp_path, fake, catalog, max_turns=2)  # d27's open side takes four
    error, _events, _took = _fails(runner)
    assert (error.code, error.status) == ("step_cap", 502)
    _clean(runner, fake)


def test_one_after_the_other_a_failed_open_side_ends_the_run_before_scoped_starts(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    fake.script("open", [stream_from_recording("open")[0], {"_exit": 3}])
    runner = make_runner(tmp_path, fake, catalog, parallel=False)
    error, _events, _took = _fails(runner)
    assert error.code == "run_failed"
    assert [c["side"] for c in fake.calls()] == ["open"]
    _clean(runner, fake)


def test_a_run_cancelled_midway_stops_both_sides(tmp_path: Path, fake: FakeClaude, catalog: Catalog) -> None:
    for side in ("open", "scoped"):
        fake.script(side, _slow(side))
    runner = make_runner(tmp_path, fake, catalog)

    async def go() -> None:
        events = Events()
        task = asyncio.create_task(runner.compare("cancelled", QUESTION, events))
        for _ in range(200):
            if {d.get("side") for n, d in events if n == "side_start"} == {"open", "scoped"}:
                break
            await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    _clean(runner, fake)


# A brief that cannot be built -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "failure",
    [
        BriefError("Edgewise could not find the brief."),
        BriefError("The embedding model is not on the server."),
        RuntimeError("anything else the engine raised"),
    ],
)
def test_a_brief_that_cannot_be_built_stops_the_run_before_anything_starts(
    tmp_path: Path,
    fake: FakeClaude,
    catalog: Catalog,
    failure: BaseException,
    caplog: pytest.LogCaptureFixture,
) -> None:
    briefer = RecordedBriefer(fail=failure)
    runner = make_runner(tmp_path, fake, catalog, briefer=briefer)
    with caplog.at_level(logging.INFO, logger="edgewise.runner"):
        error, events, _took = _fails(runner)
    assert (error.code, error.status, error.spent) == ("not_live", 503, False)  # not counted for the day
    assert error.message == "The Edgewise brief could not be built."
    assert len(briefer.calls) == 1
    assert fake.calls() == []  # neither side started: the open side spent nothing either
    assert list(events) == []  # the page plays the example run, as for any run that is not live
    assert list(runner.cfg.runs_dir.iterdir()) == []
    assert type(failure).__name__ in caplog.text  # what failed, for the owner
    assert str(failure) not in caplog.text  # never the engine's words, which may hold the question
    assert QUESTION not in caplog.text

    # The open side is untouched by it: the next run is the same run as ever.
    briefer.fail = None
    result, _events = _compare(runner)
    want = expected("open")
    got = result["sides"]["open"]
    assert (got["totals"]["tokens_in"], got["totals"]["tool_calls"]) == (want.tokens_in, want.tool_calls)
    assert got["answer"] == want.answer
    assert fake.call("open")["stdin"] == QUESTION
    _clean(runner, fake)


def test_a_brief_past_the_timeout_stops_the_run_unspent(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    runner = make_runner(tmp_path, fake, catalog, timeout_seconds=0.3, briefer=RecordedBriefer(seconds=0.8))
    error, _events, took = _fails(runner)
    assert (error.code, error.status, error.spent) == ("timeout", 504, False)
    assert took >= 0.7  # the run folder waited for the brief to let go of it
    assert fake.calls() == []
    assert list(runner.cfg.runs_dir.iterdir()) == []


def test_the_sides_keep_their_whole_time_limit_after_the_brief(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    """The open side's limit is what it was: the whole timeout from its launch, whatever the brief took.
    Brief 1.2 s and a side of 1 s or more would pass a 2 s limit shared with the brief; they fit this one."""
    for side in ("open", "scoped"):
        first, *rest = stream_from_recording(side)
        fake.script(side, [first, {"_sleep": 1.0}, *rest])
    runner = make_runner(tmp_path, fake, catalog, timeout_seconds=2.0, briefer=RecordedBriefer(seconds=1.2))
    began = time.monotonic()
    result, _events = _compare(runner)
    assert time.monotonic() - began > 2.0  # longer than one shared limit would have allowed
    assert result["sides"]["open"]["answer"] == expected("open").answer
    assert result["sides"]["scoped"]["answer"] == expected("scoped").answer
    _clean(runner, fake)


def test_a_run_cancelled_while_its_brief_is_built_leaves_nothing(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    briefer = RecordedBriefer(seconds=0.5)
    runner = make_runner(tmp_path, fake, catalog, briefer=briefer)

    async def go() -> None:
        task = asyncio.create_task(runner.compare("gone", QUESTION, Events()))
        while not briefer.calls:
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert fake.calls() == []
    assert list(runner.cfg.runs_dir.iterdir()) == []


def test_the_runner_warms_the_brief_on_the_crew_s_copy(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    briefer = RecordedBriefer()
    runner = make_runner(tmp_path, fake, catalog, briefer=briefer)
    runner.warm()
    assert briefer.warmed == [tmp_path / "stores" / "scoped.rl"]
    runner.prepared = None
    runner.warm()  # nothing to warm before the copies exist
    assert briefer.warmed == [tmp_path / "stores" / "scoped.rl"]


# Not live --------------------------------------------------------------------------------------------


def test_without_a_token_nothing_starts(tmp_path: Path, fake: FakeClaude, catalog: Catalog) -> None:
    runner = make_runner(tmp_path, fake, catalog, token=None)
    assert runner.why_not_live() == "Claude Code is not signed in on the server."
    error, _events, _took = _fails(runner)
    assert (error.code, error.status, error.spent) == ("not_live", 503, False)
    assert fake.calls() == []


def test_without_the_store_copies_nothing_starts(tmp_path: Path, fake: FakeClaude, catalog: Catalog) -> None:
    runner = make_runner(tmp_path, fake, catalog)
    runner.prepared, runner.not_live_reason = None, "The demo store is being prepared."
    assert runner.why_not_live() == "The demo store is being prepared."
    assert _fails(runner)[0].spent is False


def test_a_missing_binary_is_not_live(tmp_path: Path, fake: FakeClaude, catalog: Catalog) -> None:
    runner = make_runner(tmp_path, fake, catalog)
    fake.binary.unlink()
    assert runner.why_not_live() == "Claude Code or Relate is not installed on the server."


def test_a_binary_that_cannot_start_is_not_live(tmp_path: Path, fake: FakeClaude, catalog: Catalog) -> None:
    runner = make_runner(tmp_path, fake, catalog)
    fake.binary.chmod(0o644)  # there, but not executable
    error, _events, _took = _fails(runner)
    assert error.code == "not_live"
    assert list(runner.cfg.runs_dir.iterdir()) == []


def test_a_grant_that_cannot_be_issued_is_not_live_and_not_counted(
    tmp_path: Path, fake: FakeClaude, catalog: Catalog
) -> None:
    def broken(*_args: Any) -> Path:
        raise OSError("disk full")

    runner = make_runner(tmp_path, fake, catalog, grant_issuer=broken)
    error, _events, _took = _fails(runner)
    assert (error.code, error.spent) == ("not_live", False)
    assert fake.calls() == []
    assert list(runner.cfg.runs_dir.iterdir()) == []


def test_folders_a_crash_left_behind_are_cleared(tmp_path: Path, fake: FakeClaude, catalog: Catalog) -> None:
    runner = make_runner(tmp_path, fake, catalog)
    left = runner.cfg.runs_dir / "old-open" / "home"
    left.mkdir(parents=True)
    (left / ".claude.json").write_text("{}")
    runner.clear_leftovers()
    assert list(runner.cfg.runs_dir.iterdir()) == []
