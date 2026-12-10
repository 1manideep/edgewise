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
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient
from typer.testing import CliRunner

from edgewise import brief, hookfast, running
from edgewise.cli import app
from edgewise.grants import Home, grant_for_store
from edgewise.hook_server import HookBriefs, with_hook
from edgewise.prebrief import brief_once, hook_output, names_an_item, region_names
from edgewise.title_index import TitleIndex
from edgewise.walker import Edgewise
from tests.conftest import ROOT, SCOPES, build_store

SCOPE = SCOPES / "no-people.toml"


class Hook:
    """A store, a home with a brief grant, and the hook command's plain arguments."""

    def __init__(self, tmp_path: Path) -> None:
        self.store = build_store(tmp_path / "work.rl")
        self.home = Home(tmp_path / "home")
        grant = grant_for_store(
            self.home, self.store, agent="claude-code", scope_path=SCOPE, ttl_seconds=3600, brief=True
        )
        self.grant = self.home.grant_path("claude-code", grant.scope_id, grant.store_id)
        self.args = ["--home", str(self.home.root), "--store", str(self.store), "--grant", str(self.grant)]

    def run(self, prompt: str, *, quick_only: bool = False) -> subprocess.CompletedProcess[str]:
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
            cmd = [sys.executable, "-c", code, *self.args]
        else:
            cmd = [sys.executable, "-m", "edgewise", "brief-hook", *self.args]
        return subprocess.run(
            cmd, input=json.dumps({"prompt": prompt}), text=True, capture_output=True, env=env, check=False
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
