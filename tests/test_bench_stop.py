"""A relate bench set stops cleanly when the API refuses the account or stays unavailable: the call that
failed is not recorded as the conversation's outcome, no new conversation starts, and the same command
resumes the set. No test calls a model or the network."""

from __future__ import annotations

import json
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import anthropic
import httpx
import pytest

from edgewise.bench import providers
from edgewise.bench import world_relate_repo as wr
from edgewise.bench.arms import ToolSpec
from edgewise.bench.providers import RunStopped, ScriptedProvider, Turn, stop_reason
from edgewise.bench.runner_v2 import conversation_path
from tests.test_bench_relate_repo import (
    ROOT,
    placeholder,
    public_item,
    setup_for,
    world_for,
    write_questions,
)
from tests.test_bench_relate_repo import tiny as _tiny_world

FAKE_KEY = "sk-ant-api03-not-a-real-key-0123456789"


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    return _tiny_world.__wrapped__(tmp_path_factory)  # type: ignore[attr-defined]


def api_error(kind: type[anthropic.APIStatusError], status: int, message: str) -> anthropic.APIStatusError:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return kind(message, response=httpx.Response(status, request=request), body=None)


@pytest.mark.parametrize(
    ("error", "stops"),
    [
        (lambda: api_error(anthropic.BadRequestError, 400, "Your credit balance is too low"), True),
        (lambda: api_error(anthropic.AuthenticationError, 401, "invalid x-api-key"), True),
        (lambda: api_error(anthropic.PermissionDeniedError, 403, "no access"), True),
        (lambda: api_error(anthropic.RateLimitError, 429, "rate limited"), True),
        (lambda: api_error(anthropic.InternalServerError, 500, "server error"), True),
        (lambda: api_error(anthropic.APIStatusError, 402, "payment required"), True),
        (lambda: api_error(anthropic.BadRequestError, 400, "prompt is too long"), False),
        (lambda: ValueError("a tool result could not be read"), False),
    ],
)
def test_only_errors_about_the_account_or_the_service_stop_a_set(error: Any, stops: bool) -> None:
    why = stop_reason(error())
    assert (why is not None) == stops
    if why is not None:
        assert "HTTP" in why or "Error" in why


def test_the_stop_is_opt_in_and_never_holds_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    refused = api_error(anthropic.BadRequestError, 400, "Your credit balance is too low")

    class Refusing:
        def create(self, **_: Any) -> Any:
            raise refused

    for opt_in, expected in ((True, RunStopped), (False, anthropic.BadRequestError)):
        provider = providers.AnthropicProvider("claude-sonnet-5-5", stop_on_account_errors=opt_in)
        monkeypatch.setattr(provider._client, "messages", Refusing())
        with pytest.raises(expected) as caught:
            provider.conversation("system", []).ask("question")
        assert FAKE_KEY not in str(caught.value)


class _StopsAfter:
    """A scripted provider whose conversations, from the ``after``-th on, meet a refused account."""

    def __init__(self, inner: ScriptedProvider, after: int) -> None:
        self.inner, self.after, self.started = inner, after, 0
        self.name = inner.name
        self.lock = threading.Lock()

    def settings(self) -> dict[str, Any]:
        return self.inner.settings()

    def conversation(self, system: str, tools: Sequence[ToolSpec]) -> Any:
        with self.lock:
            self.started += 1
            refused = self.started > self.after
        if not refused:
            return self.inner.conversation(system, tools)

        class Refused:
            def ask(self, question: str) -> Turn:
                raise RunStopped("the API refused the account (BadRequestError, HTTP 400)")

            def reply(self, results: Any) -> Turn:
                raise AssertionError("never reached")

        return Refused()


def test_a_relate_set_stops_records_nothing_for_the_refused_call_and_resumes(
    tiny: tuple[Path, Path], tmp_path: Path
) -> None:
    world = world_for(tiny, "contributor")
    item = public_item(world)
    questions = write_questions(
        tmp_path / "q.toml",
        "contributor",
        [placeholder(n, "fact", [item]) for n in range(1, 6)],
    )

    def answer_at_once(question: str, tools: Sequence[ToolSpec]) -> Any:
        return lambda q, history: "Placeholder answer."

    common: dict[str, Any] = {
        "out": tmp_path / "sets",
        "set_id": "stops",
        "kind": "pilot",
        "question_files": [questions],
        "arms": ["A"],
        "jobs": 1,
        "setup": setup_for(tiny),
        "repo": ROOT,
    }
    scripted = ScriptedProvider(answer_at_once, model="scripted")
    with pytest.raises(RunStopped, match="3 of 5 conversations not run") as caught:
        wr.run_set(role="contributor", provider=_StopsAfter(scripted, after=2), **common)
    assert "Run the same command to resume" in str(caught.value)
    root = tmp_path / "sets" / "stops"
    written = sorted(p.stem for p in (root / "runs" / "r1" / "A").glob("*.jsonl"))
    assert written == ["ph-1", "ph-2"]
    assert "finished" not in json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    # The same command, once the account is fixed, runs only what is left.
    wr.run_set(role="contributor", provider=scripted, **common)
    for n in range(1, 6):
        assert conversation_path(root, 1, "A", f"ph-{n}").exists()
    assert "finished" in json.loads((root / "manifest.json").read_text(encoding="utf-8"))


def test_a_refused_account_stops_the_token_count_a_set_makes_first(monkeypatch: pytest.MonkeyPatch) -> None:
    # A set counts each arm's prompt tokens while it freezes, before any conversation: with a real key the
    # API refused the account there first (found by running the smoke stage with a made-up key).
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    refused = api_error(anthropic.AuthenticationError, 401, "invalid x-api-key")

    class Refusing:
        def count_tokens(self, **_: Any) -> Any:
            raise refused

    for opt_in, expected in ((True, RunStopped), (False, anthropic.AuthenticationError)):
        provider = providers.AnthropicProvider("claude-sonnet-5-5", stop_on_account_errors=opt_in)
        monkeypatch.setattr(provider._client, "messages", Refusing())
        with pytest.raises(expected) as caught:
            provider.count_tokens("system", [])
        assert FAKE_KEY not in str(caught.value)


def test_a_set_refused_while_it_freezes_writes_nothing_and_resumes(
    tiny: tuple[Path, Path], tmp_path: Path
) -> None:
    world = world_for(tiny, "contributor")
    questions = write_questions(
        tmp_path / "q.toml", "contributor", [placeholder(1, "fact", [public_item(world)])]
    )
    scripted = ScriptedProvider(
        lambda question, tools: lambda q, history: "Placeholder answer.", model="scripted"
    )

    class RefusedAtCount(_StopsAfter):
        def count_tokens(self, system: str, tools: Sequence[ToolSpec]) -> int:
            raise RunStopped("the API refused the account (AuthenticationError, HTTP 401)")

    common: dict[str, Any] = {
        "out": tmp_path / "sets",
        "set_id": "frozen",
        "kind": "pilot",
        "question_files": [questions],
        "arms": ["A"],
        "jobs": 1,
        "setup": setup_for(tiny),
        "repo": ROOT,
    }
    with pytest.raises(RunStopped, match="AuthenticationError"):
        wr.run_set(role="contributor", provider=RefusedAtCount(scripted, after=99), **common)
    root = tmp_path / "sets" / "frozen"
    assert not (root / "manifest.json").exists()
    wr.run_set(role="contributor", provider=scripted, **common)
    assert conversation_path(root, 1, "A", "ph-1").exists()
    assert "finished" in json.loads((root / "manifest.json").read_text(encoding="utf-8"))
