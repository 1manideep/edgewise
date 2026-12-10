"""``edgewise install claude-code``: one command adds both MCP links and the brief hook to Claude Code.

Claude Code's CLI is a fake on PATH (it records its arguments and refuses a name that exists, as the real
one does). The store is the small test one; the world v2 build is too slow for a test.
"""

from __future__ import annotations

import json
import os
import shlex
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise import install
from edgewise.cli import app
from edgewise.grants import Grant
from tests.conftest import ROOT, SCOPES, build_store

FAKE_CLAUDE = """#!{python}
import json, sys
from pathlib import Path

here = Path(__file__).parent
args = sys.argv[1:]
with open(here / "calls.jsonl", "a") as f:
    f.write(json.dumps(args) + "\\n")
state_path = here / "servers.json"
state = json.loads(state_path.read_text()) if state_path.exists() else {{}}
if args[:2] == ["mcp", "add"]:
    name, url = args[-2], args[-1]
    scope = args[args.index("--scope") + 1]
    if name in state:
        print(f"MCP server {{name}} already exists in {{scope}} config", file=sys.stderr)
        sys.exit(1)
    state[name] = url
elif args[:2] == ["mcp", "remove"]:
    name = args[-1]
    if name not in state:
        print(f"No MCP server found with name: {{name}}", file=sys.stderr)
        sys.exit(1)
    del state[name]
else:
    sys.exit(2)
state_path.write_text(json.dumps(state))
"""

URL = "http://127.0.0.1:7470"
EVENT = json.dumps({"prompt": "What fixes ATL-1?"})


class Env:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp = tmp_path
        self.project = tmp_path / "my project"  # a space, on purpose
        self.project.mkdir()
        self.home = tmp_path / "state" / ".edgewise"
        (tmp_path / "data").mkdir()
        self.store = build_store(tmp_path / "data" / "work.rl")
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        monkeypatch.setenv("PATH", str(self.bin))
        monkeypatch.delenv("EDGEWISE_HOME", raising=False)

    def fake_claude(self) -> None:
        exe = self.bin / "claude"
        exe.write_text(FAKE_CLAUDE.format(python=sys.executable))
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)

    @property
    def calls(self) -> list[list[str]]:
        path = self.bin / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    @property
    def settings_path(self) -> Path:
        return self.project / ".claude" / "settings.local.json"

    @property
    def settings(self) -> dict[str, object]:
        data: dict[str, object] = json.loads(self.settings_path.read_text())
        return data

    def run(self, *extra: str) -> tuple[int, str, str]:
        args = [
            "install", "claude-code", "--url", URL, "--store", str(self.store),
            "--grant-scope", str(SCOPES / "no-people.toml"), "--home", str(self.home),
            "--project", str(self.project), *extra,
        ]  # fmt: skip
        out = CliRunner().invoke(app, args)
        if out.exception is not None and not isinstance(out.exception, SystemExit):
            raise out.exception
        return out.exit_code, out.stdout, out.stderr

    def hook_commands(self) -> list[str]:
        entries = self.settings["hooks"]["UserPromptSubmit"]  # type: ignore[index]
        return [h["command"] for e in entries for h in e["hooks"]]


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    return Env(tmp_path, monkeypatch)


def add_args(scope: str, name: str, path: str) -> list[str]:
    return ["mcp", "add", "--transport", "http", "--scope", scope, name, URL + path]


def run_hook(command: str, cwd: Path, stdin: str = EVENT) -> subprocess.CompletedProcess[str]:
    """What Claude Code does with a hook: ``sh -c <command>``, the event on stdin, from the project."""
    shell_env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    return subprocess.run(
        ["/bin/sh", "-c", command],
        input=stdin,
        text=True,
        capture_output=True,
        cwd=cwd,
        env=shell_env,
        check=False,
    )


# --- a fresh install ----------


def test_fresh_install_adds_both_links_and_one_hook_that_prints_the_brief(env: Env) -> None:
    env.fake_claude()
    code, out, err = env.run()
    assert code == 0, err
    assert env.calls == [
        add_args("local", "edgewise-scoped", "/mcp/scoped"),
        add_args("local", "edgewise-open", "/mcp/open"),
    ]
    assert "added edgewise-scoped -> http://127.0.0.1:7470/mcp/scoped" in out
    assert "grant   claude-code may call brief until " in out
    commands = env.hook_commands()
    assert len(commands) == 1
    words = shlex.split(commands[0])
    assert words[words.index("brief-hook") + 1 :][::2] == ["--home", "--store", "--grant"]
    assert all(os.path.isabs(w) for w in [words[0], *words[words.index("brief-hook") + 2 :][::2]])
    assert str(env.home) in words
    assert str(env.store) in words
    grant_path = Path(words[-1])
    assert grant_path.is_file()
    assert "brief" in Grant.load(grant_path).tools
    # Claude Code runs the command through a shell, from the project folder.
    done = run_hook(commands[0], env.project)
    assert done.returncode == 0, done.stderr
    context = json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "ATL-1" in context
    assert 'claude -p "Using edgewise-scoped' in out
    assert "mcp__edgewise-scoped" in out
    text = env.settings_path.read_text()
    assert text.endswith("\n")
    assert text.startswith('{\n  "hooks"')
    assert not list(env.settings_path.parent.glob("*.tmp"))


def test_the_hook_ignores_a_prompt_that_names_no_item(env: Env) -> None:
    env.fake_claude()
    assert env.run()[0] == 0
    done = run_hook(env.hook_commands()[0], env.project, json.dumps({"prompt": "Fix the typo"}))
    assert done.returncode == 0
    assert done.stdout.strip() == ""


def test_scope_and_url_are_passed_to_claude(env: Env) -> None:
    env.fake_claude()
    code, _, err = env.run("--scope", "user")
    assert code == 0, err
    assert env.calls[0] == add_args("user", "edgewise-scoped", "/mcp/scoped")


# --- a re-run ----------


def test_a_rerun_updates_the_links_and_leaves_one_hook(env: Env) -> None:
    env.fake_claude()
    assert env.run()[0] == 0
    first = env.settings_path.read_text()
    (env.bin / "calls.jsonl").unlink()
    code, out, err = env.run()
    assert code == 0, err
    remove_scoped = ["mcp", "remove", "--scope", "local", "edgewise-scoped"]
    remove_open = ["mcp", "remove", "--scope", "local", "edgewise-open"]
    assert env.calls == [
        add_args("local", "edgewise-scoped", "/mcp/scoped"),
        remove_scoped,
        add_args("local", "edgewise-scoped", "/mcp/scoped"),
        add_args("local", "edgewise-open", "/mcp/open"),
        remove_open,
        add_args("local", "edgewise-open", "/mcp/open"),
    ]
    assert "updated edgewise-scoped" in out
    assert "updated edgewise-open" in out
    assert len(env.hook_commands()) == 1
    assert env.settings_path.read_text() == first
    assert "revoked " in out  # the grant renewed in place: the token it replaces


def test_a_rerun_with_another_url_ends_pointing_at_it(env: Env) -> None:
    env.fake_claude()
    assert env.run()[0] == 0
    code, _, err = env.run("--url", "http://127.0.0.1:9999/")
    assert code == 0, err
    state = json.loads((env.bin / "servers.json").read_text())
    assert state == {
        "edgewise-scoped": "http://127.0.0.1:9999/mcp/scoped",
        "edgewise-open": "http://127.0.0.1:9999/mcp/open",
    }


# --- what is already in the settings ----------


def test_other_hooks_and_keys_survive_and_an_old_edgewise_hook_is_replaced(env: Env) -> None:
    env.fake_claude()
    other_prompt = {"hooks": [{"type": "command", "command": "echo hello"}]}
    other_event = {"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]}
    old = "/old/venv/bin/edgewise brief-hook --store x.rl --grant y.token"
    mixed = {"hooks": [{"type": "command", "command": old}, {"type": "command", "command": "echo kept"}]}
    env.settings_path.parent.mkdir()
    env.settings_path.write_text(
        json.dumps(
            {
                "permissions": {"allow": ["Bash(ls)"]},
                "hooks": {"UserPromptSubmit": [other_prompt, mixed], "PreToolUse": [other_event]},
            }
        )
    )
    code, _, err = env.run()
    assert code == 0, err
    settings = env.settings
    assert settings["permissions"] == {"allow": ["Bash(ls)"]}
    hooks = settings["hooks"]
    assert hooks["PreToolUse"] == [other_event]  # type: ignore[index]
    commands = env.hook_commands()
    assert commands[0] == "echo hello"
    assert commands[1] == "echo kept"
    assert len(commands) == 3
    assert "brief-hook" in commands[2]
    assert old not in commands
    assert sum("brief-hook" in c for c in commands) == 1


def test_a_settings_file_that_is_not_json_is_left_alone(env: Env) -> None:
    env.fake_claude()
    env.settings_path.parent.mkdir()
    env.settings_path.write_bytes(b'{"hooks": {oops\n')
    code, out, err = env.run()
    assert code == 1
    assert err.strip().count("\n") == 0
    assert "settings.local.json is not valid JSON" in err
    assert env.settings_path.read_bytes() == b'{"hooks": {oops\n'
    assert env.calls == []
    assert out == ""
    assert not (env.home / "grants").exists()


# --- no claude on PATH ----------


def test_without_claude_the_links_go_to_mcp_json_and_are_approved(env: Env) -> None:
    (env.project / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"other": {"type": "http", "url": "u"}}})
    )
    env.settings_path.parent.mkdir()
    env.settings_path.write_text(json.dumps({"enabledMcpjsonServers": ["other"]}))
    code, out, err = env.run()
    assert code == 0, err
    assert "Claude Code's CLI (claude) was not found" in out
    mcp = json.loads((env.project / ".mcp.json").read_text())
    assert mcp["mcpServers"] == {
        "other": {"type": "http", "url": "u"},
        "edgewise-scoped": {"type": "http", "url": URL + "/mcp/scoped"},
        "edgewise-open": {"type": "http", "url": URL + "/mcp/open"},
    }
    assert env.settings["enabledMcpjsonServers"] == ["other", "edgewise-scoped", "edgewise-open"]
    assert len(env.hook_commands()) == 1
    # Again: merged, not doubled.
    assert env.run()[0] == 0
    assert env.settings["enabledMcpjsonServers"] == ["other", "edgewise-scoped", "edgewise-open"]
    assert len(json.loads((env.project / ".mcp.json").read_text())["mcpServers"]) == 3
    assert len(env.hook_commands()) == 1


def test_without_claude_an_mcp_json_that_is_not_json_is_left_alone(env: Env) -> None:
    (env.project / ".mcp.json").write_text("{nope")
    code, _, err = env.run()
    assert code == 1
    assert ".mcp.json is not valid JSON" in err
    assert (env.project / ".mcp.json").read_text() == "{nope"
    assert not env.settings_path.exists()


# --- --dry-run, --remove, --no-hook, a missing store ----------


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_dry_run_changes_nothing_and_issues_no_grant(env: Env) -> None:
    env.fake_claude()
    before = snapshot(env.tmp)
    code, out, err = env.run("--dry-run")
    assert code == 0, err
    assert snapshot(env.tmp) == before
    assert not env.home.exists()
    assert not env.calls
    assert (
        "would run: claude mcp add --transport http --scope local edgewise-scoped " + URL + "/mcp/scoped"
        in out
    )
    assert '"UserPromptSubmit"' in out
    assert "brief-hook" in out
    assert "nothing was changed and no grant was issued" in out


def test_dry_run_without_claude_shows_the_files_and_writes_none(env: Env) -> None:
    before = snapshot(env.tmp)
    code, out, err = env.run("--dry-run")
    assert code == 0, err
    assert snapshot(env.tmp) == before
    assert '"mcpServers"' in out
    assert '"UserPromptSubmit"' in out


def test_remove_undoes_the_links_and_the_hook_and_leaves_the_grant(env: Env) -> None:
    env.fake_claude()
    env.settings_path.parent.mkdir()
    env.settings_path.write_text(json.dumps({"model": "x", "hooks": {"Stop": [{"hooks": []}]}}))
    assert env.run()[0] == 0
    code, out, err = env.run("--remove")
    assert code == 0, err
    assert json.loads((env.bin / "servers.json").read_text()) == {}
    assert env.settings == {"model": "x", "hooks": {"Stop": [{"hooks": []}]}}
    assert "The grant is left" in out
    assert "edgewise grant revoke" in out
    assert list((env.home / "grants").glob("claude-code.*.token"))
    code, out, _ = env.run("--remove")  # nothing left to remove
    assert code == 0
    assert "was not there" in out


def test_remove_without_claude(env: Env) -> None:
    assert env.run()[0] == 0
    code, _, err = env.run("--remove")
    assert code == 0, err
    assert json.loads((env.project / ".mcp.json").read_text()) == {"mcpServers": {}}
    assert env.settings == {"enabledMcpjsonServers": []}


def test_no_hook_adds_only_the_links(env: Env) -> None:
    env.fake_claude()
    code, out, err = env.run("--no-hook")
    assert code == 0, err
    assert len(env.calls) == 2
    assert not env.settings_path.exists()
    assert "hook    skipped (--no-hook)" in out
    assert "The hook adds" not in out


def test_a_missing_store_is_one_sentence(env: Env) -> None:
    env.fake_claude()
    env.store = env.tmp / "data" / "nowhere.rl"
    code, out, err = env.run()
    assert code == 1
    assert out == ""
    assert err.count("\n") == 1
    assert "run edgewise demo once first" in err
    assert env.calls == []
    assert not env.settings_path.exists()


# --- the command the hook runs ----------


def test_the_hook_command_is_the_running_edgewise_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "bin dir" / "edgewise"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\n")
    monkeypatch.setattr(sys, "argv", [str(script), "install"])
    assert install.edgewise_command() == [str(script)]
    monkeypatch.setattr(sys, "argv", ["pytest"])
    monkeypatch.setenv("PATH", str(script.parent))
    script.chmod(0o755)
    assert install.edgewise_command() == [str(script)]
    monkeypatch.setenv("PATH", str(tmp_path))
    assert install.edgewise_command() == [sys.executable, "-m", "edgewise"]


def test_a_hook_into_uvxs_cache_is_called_out(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    env.fake_claude()
    cached = ["/home/u/.cache/uv/archive-v0/abc/bin/edgewise"]
    monkeypatch.setattr(install, "edgewise_command", lambda: cached)
    code, out, err = env.run()
    assert code == 0, err
    assert "points into uvx's cache" in out
    assert "uv tool install edgewise" in out


@pytest.mark.parametrize(
    ("command", "ours"),
    [
        ("/x/bin/edgewise brief-hook --store a", True),
        ("'/my dir/bin/edgewise' brief-hook --store a", True),
        ("/usr/bin/python3 -m edgewise brief-hook --store a", True),
        ("/x/bin/edgewise serve --store a", False),
        ("/x/bin/other brief-hook", False),
        ("echo 'unclosed", False),
    ],
)
def test_which_hooks_are_ours(command: str, ours: bool) -> None:
    assert install.is_our_hook(command) is ours


def test_the_help_lists_the_command() -> None:
    out = CliRunner().invoke(app, ["install", "--help"])
    assert out.exit_code == 0
    assert "claude-code" in out.stdout
