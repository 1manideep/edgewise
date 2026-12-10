"""The prompt hook's quick path (hookfast.py), the demo's record (running.py) and the demo's hook brief
(hook_server.py).

A prompt that names nothing is answered from the names file without opening the store; the names file
is retired by any change to what it was built from; the quick check never skips a prompt the full brief
attaches to; the demo answers a prompt exactly as the hook's own process does, and only to a caller that
holds the grant. ``edgewise install claude-code`` points the links at the demo the record names.
"""

from __future__ import annotations

import io
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient
from typer.testing import CliRunner

from edgewise import brief, brief_keys, brief_topics, hookfast, running
from edgewise.cli import app
from edgewise.grants import FileRevocationStore, Grant, Home, grant_for_store, revoke
from edgewise.hook_server import HookBriefs, with_hook
from edgewise.prebrief import brief_once, hook_output, names_an_item, region_names
from edgewise.title_index import TitleIndex
from edgewise.walker import Edgewise
from tests.conftest import ROOT, SCOPES, build_store

SCOPE = SCOPES / "no-people.toml"


class Hook:
    """A store, a home with a brief grant, and the hook command's plain arguments."""

    def __init__(self, tmp_path: Path, *, ttl: float = 3600, brief: bool = True) -> None:
        self.store = build_store(tmp_path / "work.rl")
        self.home = Home(tmp_path / "home")
        grant = grant_for_store(
            self.home, self.store, agent="claude-code", scope_path=SCOPE, ttl_seconds=ttl, brief=brief
        )
        self.token_id = grant.token_id
        self.grant = self.home.grant_path("claude-code", grant.scope_id, grant.store_id)
        self.args = ["--home", str(self.home.root), "--store", str(self.store), "--grant", str(self.grant)]

    def run(
        self,
        prompt: str,
        *,
        quick_only: bool = False,
        session: str | None = None,
        cwd: Path | None = None,
        args: list[str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """The hook as Claude Code runs it: a new process, the event on stdin. ``quick_only`` runs the
        quick path alone and prints its status and whether the walker or the store was imported."""
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        env.pop("EDGEWISE_HOME", None)
        if quick_only:
            code = (
                "import sys\nfrom edgewise.hookfast import run\nstatus = run(sys.argv[1:])\n"
                "heavy = [m for m in ('edgewise.walker', 'edgewise.store', 'numpy') if m in sys.modules]\n"
                "print(status, heavy, file=sys.stderr)\n"
            )
            cmd = [sys.executable, "-c", code, *(args or self.args)]
        else:
            cmd = [sys.executable, "-m", "edgewise", "brief-hook", *(args or self.args)]
        event = {"prompt": prompt, **({"session_id": session} if session else {})}
        return subprocess.run(
            cmd, input=json.dumps(event), text=True, capture_output=True, env=env, check=False, cwd=cwd
        )

    def run_old(self, prompt: str) -> subprocess.CompletedProcess[str]:
        """The hook through a console script written before entry.py: straight into ``edgewise.cli:app``.
        Its stderr ends with how many times the walker opened the store."""
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        env.pop("EDGEWISE_HOME", None)
        code = (
            "import atexit, sys\n"
            "import edgewise.walker as walker\n"
            "opened = []\n"
            "real = walker.Edgewise.open\n"
            "walker.Edgewise.open = lambda *a, **k: (opened.append(1), real(*a, **k))[1]\n"
            "atexit.register(lambda: print('opened', len(opened), file=sys.stderr))\n"
            "from edgewise.cli import app\n"
            "sys.exit(app())\n"
        )
        return subprocess.run(
            [sys.executable, "-c", code, "brief-hook", *self.args],
            input=json.dumps({"prompt": prompt}),
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )

    def names_file(self) -> Path:
        return hookfast.names_path(self.home.root, self.grant)


@pytest.fixture
def hook(tmp_path: Path) -> Hook:
    return Hook(tmp_path)


def test_the_planners_patterns_are_the_quick_paths() -> None:
    assert hookfast.KEYLIKE.pattern == brief._KEYLIKE.pattern
    assert hookfast.KEY_MARK.pattern == brief._KEY_MARK.pattern
    assert hookfast.QUOTED.pattern == brief._QUOTED.pattern
    assert hookfast.DOTS_BEFORE.pattern == brief._DOTS_BEFORE.pattern
    assert hookfast.HANDLE.pattern == brief_topics._HANDLE.pattern


@pytest.mark.parametrize(
    ("args", "plain"),
    [
        (["--home", "h", "--store", "s", "--grant", "g"], {"--home": "h", "--store": "s", "--grant": "g"}),
        (["--grant=g", "--home=h"], {"--grant": "g", "--home": "h"}),
        (["--grant", "g"], {"--grant": "g"}),
        (["--home", "h"], None),  # no grant: the full command says why
        (["--grant", "g", "--as-of", "2026-01-01"], None),
        (["--grant", "g", "--grant", "h"], None),
        (["--grant"], None),
        (["--grant", "--home"], None),
        (["--set", "x=1", "--grant", "g"], None),
    ],
)
def test_only_the_installers_plain_form_takes_the_quick_path(
    args: list[str], plain: dict[str, str] | None
) -> None:
    assert hookfast._plain(args) == plain


def test_a_prompt_that_names_nothing_never_opens_the_store(hook: Hook) -> None:
    first = hook.run("Refactor src/report_filter.py")  # the full path: it writes the names file
    assert first.returncode == 0, first.stderr
    assert first.stdout == ""
    assert hook.names_file().is_file()
    assert oct(hook.names_file().stat().st_mode & 0o777) == "0o600"
    quick = hook.run("Refactor src/report_filter.py", quick_only=True)
    assert quick.returncode == 0
    assert quick.stderr.strip() == "0 []"  # answered, and neither the walker, the store nor numpy loaded
    # A prompt that names an item goes on to the full path (no demo runs here).
    named = hook.run("What fixes ATL-1?", quick_only=True)
    assert named.stderr.strip() == "None []"


def test_a_console_script_from_before_the_entry_takes_the_quick_path_too(hook: Hook) -> None:
    """An install made before entry.py keeps a console script that runs ``edgewise.cli:app``. Its brief-hook
    tries the quick path itself, once, so a prompt that names nothing never opens the store there either."""
    assert hook.run("warm up").returncode == 0  # the full path writes the names file
    nothing = hook.run_old("Refactor src/report_filter.py")
    assert (nothing.returncode, nothing.stdout, nothing.stderr.strip()) == (0, "", "opened 0")
    named = hook.run_old("What fixes ATL-1?")  # no demo runs here: the full path, once
    assert named.returncode == 0, named.stderr
    assert named.stderr.strip().endswith("opened 1")
    assert "ATL-1" in named.stdout
    assert named.stdout == hook.run("What fixes ATL-1?").stdout


def test_the_quick_path_gives_what_the_full_path_gives(hook: Hook) -> None:
    hook.run("warm up")
    assert hook.names_file().is_file()
    for prompt in ("What fixes ATL-1?", "Fix the typo", "atl-1 blocks what?", ""):
        whole = hook.run(prompt)
        assert whole.returncode == 0, whole.stderr
        if not hookfast.may_name(prompt, _names(hook)):
            assert whole.stdout == ""
    assert "ATL-1" in hook.run("What fixes ATL-1?").stdout


def _names(hook: Hook) -> hookfast.Names:
    print_ = hookfast.fingerprint(hook.store, hook.grant, hook.home.root)
    assert print_ is not None
    names = hookfast.read_names(hook.names_file(), print_)
    assert names is not None
    return names


def test_any_change_to_what_the_names_come_from_retires_them(
    hook: Hook, monkeypatch: pytest.MonkeyPatch
) -> None:
    hook.run("warm up")
    root, path = hook.home.root, hook.names_file()

    def current() -> bool:
        print_ = hookfast.fingerprint(hook.store, hook.grant, root)
        return print_ is not None and hookfast.read_names(path, print_) is not None

    assert current()
    monkeypatch.setenv("EDGEWISE_LIFECYCLE_ENABLED", "off")
    assert not current()
    monkeypatch.delenv("EDGEWISE_LIFECYCLE_ENABLED")
    assert current()
    (root / "edgewise.toml").write_text("")
    assert not current()
    (root / "edgewise.toml").unlink()
    assert current()
    (root / "lifecycle").mkdir()
    (root / "lifecycle" / "x.jsonl").write_text("")
    assert not current()
    (root / "lifecycle" / "x.jsonl").unlink()
    assert current()
    grant_text = hook.grant.read_bytes()
    hook.grant.write_bytes(grant_text + b"\n")
    assert not current()
    hook.grant.write_bytes(grant_text)
    assert current()
    stat = hook.store.stat()
    os.utime(hook.store, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert not current()
    # The clock passing the lifecycle view's next change retires them too.
    body = json.loads(path.read_text())
    body["valid_until"] = 100.0
    path.write_text(json.dumps(body))
    os.utime(hook.store, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert hookfast.read_names(path, body["fingerprint"], now=99.0) is not None
    assert hookfast.read_names(path, body["fingerprint"], now=100.0) is None


def test_the_quick_check_never_skips_a_prompt_the_brief_attaches_to(store_path: Path, tmp_path: Path) -> None:
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, store_path, agent="check", scope_path=SCOPE, ttl_seconds=3600, brief=True)
    with Edgewise.open(store_path, grant=grant, home=home) as ew:
        brief_once(ew, "warm up")
        body = region_names(ew)
        assert body is not None
        names = hookfast.Names(
            frozenset(body["keys"]),
            TitleIndex({t: ["*"] for t in body["titles"]}),
            tuple(frozenset(p) for p in body["pins"]),
        )
        lex = ew.briefer.lex
        prompts = ["Fix the typo", "Refactor src/app.py", "Bump to v1.2.3", "Check PR-12"]
        for node_id, title in sorted(lex.gists.items()):
            key = node_id.partition(":")[2]
            prompts += [f"what about {key}?", f"({key.lower()})", f'Status of "{title.upper()}!"']
            prompts += [f"Tell me about {title}", f"the {title.lower()} thing"]
            if (tracker := brief_keys.TRACKER.fullmatch(key)) is not None:  # written another way: "atl 1"
                prompts += [
                    f"what about {tracker[1].lower()} {tracker[2]}?",
                    f"{tracker[1]}{tracker[2]} again",
                ]
            if "/" in key:  # a path by its tail, and under a dot folder
                prompts += [f"open {key.rsplit('/', 1)[1]}", f"see .{key}"]
        attached = 0
        for prompt in prompts:
            full = names_an_item(brief_once(ew, prompt))
            attached += full
            assert hookfast.may_name(prompt, names) or not full, prompt
        assert attached > len(lex.gists)  # the corpus does reach items


def test_the_demo_answers_exactly_as_the_hook_does_and_only_to_the_grants_holder(hook: Hook) -> None:
    briefs = HookBriefs(hook.store, hook.home)
    held = json.loads(hook.grant.read_text())
    body = {
        "agent": held["agent"],
        "scope_id": held["scope_id"],
        "store_id": held["store_id"],
        "token": held["token"],
        "env": hookfast.env_digest(),
        "names": True,
    }
    try:
        for prompt in ("What fixes ATL-1?", "Fix the typo", "atl-1 and ATL-2?"):
            status, reply = briefs.answer({**body, "prompt": prompt})
            assert status == 200
            with Edgewise.open(hook.store, grant=hook.grant, home=hook.home) as ew:
                assert reply["output"] == hook_output(ew, {"prompt": prompt})
            assert set(reply["names"]) == {"keys", "titles", "pins", "valid_until"}
        assert briefs.answer({**body, "prompt": "x", "token": held["token"][:-2] + "AA"})[0] == 403
        assert briefs.answer({**body, "prompt": "x", "agent": "someone-else"})[0] == 403
        assert briefs.answer({**body, "prompt": "x", "scope_id": "../../x"})[0] == 403
        assert briefs.answer({**body, "prompt": "x", "env": "0" * 64})[0] == 409
        assert briefs.answer({**body, "prompt": 1})[0] == 400
    finally:
        briefs.close()
    plain = grant_for_store(hook.home, hook.store, agent="no-brief", scope_path=SCOPE, ttl_seconds=3600)
    no_brief = json.loads(hook.home.grant_path("no-brief", plain.scope_id, plain.store_id).read_text())
    briefs = HookBriefs(hook.store, hook.home)
    try:
        refused = {**body, "agent": "no-brief", "token": no_brief["token"], "prompt": "x"}
        assert briefs.answer(refused)[0] == 403
    finally:
        briefs.close()


def test_the_hook_route_answers_loopback_json_only(hook: Hook) -> None:
    ui = Starlette()
    routed, close = with_hook(ui, hook.store, hook.home)
    try:
        far = TestClient(routed, client=("192.0.2.1", 5000))
        assert far.post(hookfast.HOOK_PATH, json={}).status_code == 403
        near = TestClient(routed, client=("127.0.0.1", 5000))
        assert near.post(hookfast.HOOK_PATH, content=b"{}").status_code == 415
        assert near.post(hookfast.HOOK_PATH, json=[1]).status_code == 400
        too_big = {"prompt": "x" * (70 * 1024)}
        assert near.post(hookfast.HOOK_PATH, json=too_big).status_code == 413
        assert near.get(hookfast.HOOK_PATH).status_code == 404  # not the route: the UI has no such page
    finally:
        close()


# --- the demo's record ---------------------------------------------------------------------------------


def _listening() -> socket.socket:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    return sock


def test_a_record_is_believed_only_while_its_process_lives_and_its_port_answers(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert running.running_demo(home) is None
    with _listening() as sock:
        port = sock.getsockname()[1]
        record = running.write_record(home, host="127.0.0.1", port=port, store=tmp_path / "s.rl")
        assert record.pid == os.getpid()
        assert running.running_demo(home) == record
        assert not list(home.glob("*.tmp"))
    assert running.running_demo(home) is None  # the port no longer answers
    body = json.loads(running.record_path(home).read_text())
    with _listening() as sock:
        body["port"] = sock.getsockname()[1]
        body["pid"] = 2**22 + 1  # above Linux's pid limit: no such process
        running.record_path(home).write_text(json.dumps(body))
        assert running.running_demo(home) is None
    running.record_path(home).write_text("not json")
    assert running.running_demo(home) is None
    running.write_record(home, host="127.0.0.1", port=1, store=tmp_path / "s.rl")
    running.remove_record(home)
    assert not running.record_path(home).exists()


def test_the_demo_is_recorded_while_it_serves_and_keeps_another_demos_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uvicorn

    from edgewise.cli import _serve_demo

    home, store = tmp_path / "home", tmp_path / "s.rl"
    seen: list[running.DemoRecord | None] = []
    monkeypatch.setattr(uvicorn, "run", lambda app_, **kw: seen.append(running.read_record(home)))
    _serve_demo(object(), 7611, Home(home), store)
    assert seen[0] is not None
    assert (seen[0].pid, seen[0].port, seen[0].store) == (os.getpid(), 7611, os.path.abspath(store))
    assert not running.record_path(home).exists()  # gone once the server stops

    def stops(app_: object, **kw: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(uvicorn, "run", stops)
    with pytest.raises(KeyboardInterrupt):
        _serve_demo(object(), 7611, Home(home), store)
    assert not running.record_path(home).exists()  # and when it stops on a signal
    with _listening() as sock:  # another demo on this home still answers: its record stays
        other = running.write_record(home, host="127.0.0.1", port=sock.getsockname()[1], store=store)
        body = json.loads(running.record_path(home).read_text())
        body["pid"] = os.getppid()
        running.record_path(home).write_text(json.dumps(body))
        monkeypatch.setattr(uvicorn, "run", lambda app_, **kw: seen.append(running.read_record(home)))
        _serve_demo(object(), 7612, Home(home), store)
        assert seen[-1] is not None
        assert seen[-1].port == other.port
        assert running.read_record(home) == seen[-1]


def test_the_home_is_the_one_both_commands_use(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EDGEWISE_HOME", raising=False)
    assert running.home_root(None) == Path(os.path.abspath(Home().root))
    monkeypatch.setenv("EDGEWISE_HOME", str(tmp_path / "env-home"))
    assert running.home_root(None) == tmp_path / "env-home" == Path(os.path.abspath(Home().root))
    assert running.home_root(tmp_path / "given") == tmp_path / "given"


def _install(tmp_path: Path, store: Path, home: Path, *extra: str) -> tuple[int, str]:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    args = ["install", "claude-code", "--grant-scope", str(SCOPE), "--home", str(home)]
    out = CliRunner().invoke(app, [*args, "--project", str(project), *extra])
    return out.exit_code, out.stdout + out.stderr


def test_install_points_the_links_at_the_running_demo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "no-bin"))  # no claude: the links go to .mcp.json
    store = build_store(tmp_path / "work.rl")
    home = tmp_path / "home"
    mcp = tmp_path / "project" / ".mcp.json"
    code, out = _install(tmp_path, store, home, "--store", str(store))
    assert code == 0, out
    assert f"none is running on {home}, so the links point at http://127.0.0.1:7470; give --url" in out
    assert "7470/mcp/scoped" in mcp.read_text()
    with _listening() as sock:
        port = sock.getsockname()[1]
        running.write_record(home, host="127.0.0.1", port=port, store=store)
        code, out = _install(tmp_path, store, home)  # no --store: the demo's own
        assert code == 0, out
        assert f"demo    running on http://127.0.0.1:{port} (process {os.getpid()})" in out
        servers = json.loads(mcp.read_text())["mcpServers"]
        assert servers["edgewise-scoped"]["url"] == f"http://127.0.0.1:{port}/mcp/scoped"
        assert str(store) in out  # the hook briefs from the store the demo serves
        code, out = _install(tmp_path, store, home, "--url", "http://127.0.0.1:7999/", "--store", str(store))
        assert code == 0, out
        assert "demo    " not in out  # an explicit --url always wins
        assert (
            json.loads(mcp.read_text())["mcpServers"]["edgewise-open"]["url"]
            == "http://127.0.0.1:7999/mcp/open"
        )


def test_the_default_grant_scope_is_the_crew_region_the_scoped_link_serves() -> None:
    from edgewise import install
    from edgewise.demo.worlds import V2
    from edgewise.resources import SHIPPED, shipped

    assert V2.agents[V2.links["scoped"]] == install.DEFAULT_GRANT_SCOPE
    assert install.DEFAULT_GRANT_SCOPE in SHIPPED  # an installed wheel carries it
    assert shipped(install.DEFAULT_GRANT_SCOPE).is_file()


def test_the_entry_runs_every_other_command(monkeypatch: pytest.MonkeyPatch) -> None:
    from edgewise import entry

    monkeypatch.setattr(sys, "argv", ["edgewise", "--help"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    with pytest.raises(SystemExit) as done:
        entry.main()
    assert done.value.code == 0


# A grant that cannot be used: Claude is told, once per session ----------------------------------------------

PROMPT = "What fixes ATL-1?"
VIAS = ["process", "full"]


def _fire(hook: Hook, via: str, session: str | None, prompt: str = PROMPT) -> tuple[int, str, str]:
    """The hook once, as (status, stdout, stderr). ``process`` is Claude Code's way (a new process, the
    quick path first); ``full`` runs the command in this process, which takes the walker's checks."""
    if via == "process":
        done = hook.run(prompt, session=session)
        return done.returncode, done.stdout, done.stderr
    event = {"prompt": prompt, **({"session_id": session} if session else {})}
    result = CliRunner().invoke(app, ["brief-hook", *hook.args], input=json.dumps(event))
    return result.exit_code, result.stdout, result.stderr


def _notice(out: str) -> dict[str, Any]:
    """The notice on stdout, checked to be exactly the hook JSON Claude Code reads: one line, a warning for
    the user and context for the model, nothing that blocks."""
    assert out.endswith("\n")
    assert out.count("\n") == 1
    body = json.loads(out)
    assert set(body) == {"systemMessage", "hookSpecificOutput"}  # no "decision", no "continue"
    detail = body["hookSpecificOutput"]
    assert set(detail) == {"hookEventName", "additionalContext"}
    assert detail["hookEventName"] == "UserPromptSubmit"
    for text in (body["systemMessage"], detail["additionalContext"]):
        assert isinstance(text, str)
        assert text
        assert "—" not in text
        assert " -- " not in text
    return body  # type: ignore[no-any-return]


def _command(body: dict[str, Any]) -> list[str]:
    """The fixing command both lines of a notice carry, as words."""
    user, model = body["systemMessage"], body["hookSpecificOutput"]["additionalContext"]
    start = user.index("edgewise grant issue")
    command = user[start:].split(" (or run")[0]
    assert model.split("tell them to run: ")[1].startswith(command)
    return shlex.split(command)


def _option(words: list[str], name: str) -> str:
    return words[words.index(name) + 1]


def _expired(tmp_path: Path) -> Hook:
    made = Hook(tmp_path, ttl=1)
    time.sleep(1.3)
    return made


@pytest.mark.parametrize("via", VIAS)
def test_a_missing_grant_is_told_once_per_session_then_quiet(hook: Hook, via: str) -> None:
    hook.grant.unlink()
    code, out, err = _fire(hook, via, "s-1")
    assert (code, err) == (0, "")  # exit 0: stdout is read as the hook's JSON, and 2 would block the prompt
    body = _notice(out)
    assert body["systemMessage"].startswith(
        f"Edgewise added no evidence: there is no grant file at {hook.grant}. "
    )
    model = body["hookSpecificOutput"]["additionalContext"]
    assert model.startswith("Edgewise could not add evidence from the team graph to this prompt: ")
    assert "If the user asks about tickets or other items of the team graph, tell them to run: " in model
    words = _command(body)
    assert words[:3] == ["edgewise", "grant", "issue"]
    assert _option(words, "--agent") == "claude-code"  # the agent in the file's name
    assert _option(words, "--scope").endswith("no-people.toml")  # and its scope id
    assert _option(words, "--store") == str(hook.store)
    assert words[-3:] == ["--brief", "--ttl", "30d"]
    # The same session again: as quiet as the hook always was, exit 1 and the reason on stderr.
    code, out, err = _fire(hook, via, "s-1")
    assert (code, out) == (1, "")
    assert err.startswith(
        f"edgewise brief-hook added no evidence to this prompt: No grant file at {hook.grant}."
    )
    assert _fire(hook, via, "s-2")[0] == 0  # another session is told again


@pytest.mark.parametrize("via", VIAS)
def test_a_prompt_with_no_session_id_is_told_every_time(hook: Hook, via: str) -> None:
    hook.grant.unlink()
    for _ in range(3):
        code, out, err = _fire(hook, via, None)
        assert (code, err) == (0, "")
        _notice(out)
    assert not list((hook.home.root / "hook").glob("notified-*"))  # nothing was recorded


@pytest.mark.parametrize("via", VIAS)
def test_an_expired_grant_names_the_date_and_the_scope_file(tmp_path: Path, via: str) -> None:
    hook = _expired(tmp_path)
    code, out, err = _fire(hook, via, "s-1")
    assert (code, err) == (0, "")
    body = _notice(out)
    ended = json.loads(hook.grant.read_text())["expires_at"]
    when = datetime.fromisoformat(ended).astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    assert body["systemMessage"].startswith(
        f"Edgewise added no evidence: the grant {hook.grant} expired on {when}. Renew it: "
        "edgewise grant issue "
    )
    assert (
        f"its grant expired on {when}. If the user asks about tickets"
        in (body["hookSpecificOutput"]["additionalContext"])
    )
    words = _command(body)
    assert Path(_option(words, "--scope")).read_bytes() == SCOPE.read_bytes()
    assert _option(words, "--agent") == "claude-code"
    assert "edgewise install claude-code" in body["systemMessage"]  # the installer's grant: it renews it too
    code, out, err = _fire(hook, via, "s-1")
    assert (code, out) == (1, "")
    assert f"the grant {hook.grant} expired on {when}" in err


def test_the_scope_file_is_found_by_its_digest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A file with the grant's scope id but another scope in it is not the one named."""
    home = Home(tmp_path / "home")
    store = build_store(tmp_path / "work.rl")
    grant = grant_for_store(home, store, agent="a", scope_path=SCOPE, ttl_seconds=3600, brief=True)
    work = tmp_path / "work"
    (work / "scopes").mkdir(parents=True)
    other = (SCOPES / "open.toml").read_text()
    decoy = other.replace(f'id = "{_scope_id(other)}"', f'id = "{grant.scope_id}"', 1)
    (work / "scopes" / "a-decoy.toml").write_text(decoy)
    shutil.copy(SCOPE, work / "scopes" / "z-real.toml")
    monkeypatch.chdir(work)
    assert hookfast.scope_file_for(grant.scope_id, grant.scope_digest) == ("scopes/z-real.toml", True)
    named, exact = hookfast.scope_file_for(grant.scope_id, "0" * 64)  # no digest matches: the id's first file
    assert (named, exact) == ("scopes/a-decoy.toml", False)
    assert hookfast.scope_file_for("no-such-scope", None) == ("<the scope file for no-such-scope>", False)


def _scope_id(text: str) -> str:
    return str(tomllib.loads(text)["id"])


@pytest.mark.parametrize("via", VIAS)
def test_a_revoked_grant_is_told(hook: Hook, via: str) -> None:
    revoke(hook.home, hook.token_id)
    code, out, err = _fire(hook, via, "s-1")
    assert (code, err) == (0, "")
    body = _notice(out)
    assert body["systemMessage"].startswith(
        f"Edgewise added no evidence: the grant {hook.grant} was revoked. Issue a new one: "
        "edgewise grant issue "
    )
    assert _fire(hook, via, "s-1")[0] == 1


def test_a_revoked_root_is_told_by_the_full_path(hook: Hook) -> None:
    """A revoked root is not in the grant file's plain fields: the quick path hands on and the walker's
    check finds it."""
    grant = Grant.load(hook.grant)
    FileRevocationStore(hook.home.revoked_path).revoke_root(grant.token.root_id)
    code, out, err = _fire(hook, "process", "s-1")
    assert (code, err) == (0, "")
    assert "was revoked" in _notice(out)["systemMessage"]


def test_a_grant_that_does_not_allow_brief_is_told(tmp_path: Path) -> None:
    hook = Hook(tmp_path, brief=False)
    code, out, err = _fire(hook, "process", "s-1")
    assert (code, err) == (0, "")
    body = _notice(out)
    assert "does not allow brief. Issue it again with --brief: edgewise grant issue" in body["systemMessage"]
    assert "--brief" in _command(body)
    code, out, err = _fire(hook, "process", "s-1")
    assert (code, out) == (1, "")
    assert "does not allow brief" in err


def test_a_grant_file_that_does_not_read_is_told_as_invalid(hook: Hook) -> None:
    hook.grant.write_text("not json at all")
    code, out, err = _fire(hook, "process", "s-1")
    assert (code, err) == (0, "")
    body = _notice(out)
    assert "Issue a new one: edgewise grant issue --agent claude-code" in body["systemMessage"]
    code, out, err = _fire(hook, "process", "s-1")
    assert (code, out) == (1, "")
    assert err.startswith("edgewise brief-hook added no evidence to this prompt: ")


@pytest.mark.parametrize("via", VIAS)
def test_the_command_in_the_notice_runs_and_the_hook_works_again(tmp_path: Path, via: str) -> None:
    hook = _expired(tmp_path)
    words = _command(_notice(_fire(hook, via, "s-1")[1]))
    done = CliRunner().invoke(app, words[1:])  # the words after "edgewise"
    assert done.exit_code == 0, done.output
    code, out, err = _fire(hook, via, "s-1")  # the same session, now with a grant that works
    assert (code, err) == (0, "")
    assert "ATL-1" in out
    assert "systemMessage" not in out


def test_the_command_for_a_missing_grant_runs_too(hook: Hook) -> None:
    hook.grant.unlink()
    words = _command(_notice(_fire(hook, "process", "s-1")[1]))
    done = CliRunner().invoke(app, words[1:])
    assert done.exit_code == 0, done.output
    assert hook.grant.is_file()
    assert "ATL-1" in _fire(hook, "process", "s-2")[1]


def test_the_notice_holds_nothing_secret(tmp_path: Path) -> None:
    hook = _expired(tmp_path)
    body = json.loads(hook.grant.read_text())
    secrets = [str(body["token"]), str(body["token_id"])]
    for session in ("s-1", None):
        done = hook.run(PROMPT, session=session)
        assert done.returncode == 0
        record = "".join(p.read_text() for p in (hook.home.root / "hook").glob("notified-*"))
        for text in (done.stdout, done.stderr, record):
            assert all(secret not in text for secret in secrets)


def test_the_session_record_is_private_and_never_fails_the_hook(hook: Hook) -> None:
    hook.grant.unlink()
    assert _fire(hook, "process", "s-1")[0] == 0
    (record,) = (hook.home.root / "hook").glob("notified-*.json")
    assert oct(record.stat().st_mode & 0o777) == "0o600"
    assert json.loads(record.read_text())["sessions"] == ["s-1:missing"]
    # A home whose hook folder cannot be written: the notice is still given, every time.
    shutil.rmtree(hook.home.root / "hook")
    (hook.home.root / "hook").write_text("a file where the folder should be")
    for _ in range(2):
        code, out, err = _fire(hook, "process", "s-1")
        assert (code, err) == (0, "")
        _notice(out)


def test_the_record_keeps_a_bounded_number_of_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hookfast, "SESSIONS_KEPT", 3)
    path = tmp_path / "hook" / "notified-x.json"
    for n in range(6):
        hookfast._remember(path, f"s-{n}:missing")
    assert json.loads(path.read_text())["sessions"] == ["s-3:missing", "s-4:missing", "s-5:missing"]


def test_a_grant_problem_is_answered_before_the_walker_loads(tmp_path: Path) -> None:
    gone = Hook(tmp_path / "a")
    gone.grant.unlink()
    old = _expired(tmp_path / "b")
    for hook in (gone, old):
        done = hook.run(PROMPT, quick_only=True, session="s-1")
        assert done.stderr.strip() == "0 []"  # answered, with no walker, store or numpy imported
        _notice(done.stdout)


def test_the_notice_names_the_relative_scope_file_from_a_checkout(hook: Hook) -> None:
    hook.grant.unlink()
    done = hook.run(PROMPT, session="s-1", cwd=ROOT)
    assert _option(_command(_notice(done.stdout)), "--scope") == "scopes/no-people.toml"


@pytest.mark.parametrize("args", [["--store", "missing.rl"], ["--grant", "x.token", "--store", "missing.rl"]])
def test_every_other_failure_keeps_its_exit_1_and_stderr(hook: Hook, args: list[str]) -> None:
    done = hook.run(PROMPT, session="s-1", args=["--home", str(hook.home.root), *args])
    assert (done.returncode, done.stdout) == (1, "")
    assert done.stderr.startswith("edgewise brief-hook added no evidence to this prompt: ")


def test_the_quick_paths_failed_status_is_the_commands() -> None:
    from edgewise import cli

    assert hookfast.FAILED == cli.HOOK_FAILED == 1  # never 2, which Claude Code reads as "block"
