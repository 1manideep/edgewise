"""The compare runner's settings, how a side is launched, and the store copies it runs on.

The copies are made for real here, from world v2 (hashed vectors, the same items and links): the crew
region is written by the engine and held against the bench's crew set, and a region with one private
item in it keeps the runner from going live."""

from __future__ import annotations

import json
import shutil
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from edgewise import Home, grant_for_store
from edgewise.bench.score_v2 import PRIMARY_MODEL
from edgewise.bench.v2 import BASE_PROMPT
from edgewise.runner import __main__ as runner_main
from edgewise.runner.__main__ import build, check, main, once, ready
from edgewise.runner.config import DEFAULT_MODEL, SITE_ORIGINS, ConfigError, RunnerConfig, is_sonnet
from edgewise.runner.launch import RunDirs, Side, argv_for, env_for, prepare_launch, write_mcp_config
from edgewise.runner.prepare import PrepareError, file_sha256, issue_grant, prepare
from edgewise.runner.run import Runner
from tests.conftest import ROOT

# Settings ---------------------------------------------------------------------------------------------


def test_the_defaults_are_the_benchs() -> None:
    cfg = RunnerConfig()
    assert cfg.model == DEFAULT_MODEL == PRIMARY_MODEL
    assert cfg.allowed_origins == SITE_ORIGINS == ("https://edgewise-relate.web.app",)
    assert (cfg.max_concurrent, cfg.timeout_seconds, cfg.prompt_mode, cfg.effort) == (
        1,
        90.0,
        "replace",
        None,
    )
    assert cfg.scope_path.name == "scope-crew.toml"


def test_the_packaged_crew_scope_is_the_benchs_byte_for_byte() -> None:
    packaged = RunnerConfig().scope_path
    assert packaged.parent == ROOT / "src" / "edgewise" / "runner"
    assert packaged.read_bytes() == (ROOT / "bench" / "v2" / "scope-crew.toml").read_bytes()


def test_settings_from_the_environment() -> None:
    env = {
        "EDGEWISE_RUNNER_CLAUDE": "/usr/local/bin/claude",
        "EDGEWISE_RUNNER_MODEL": "claude-sonnet-5",
        "EDGEWISE_RUNNER_EFFORT": "high",
        "EDGEWISE_RUNNER_PROMPT_MODE": "append",
        "EDGEWISE_RUNNER_RELATE": "/usr/local/bin/relate",
        "EDGEWISE_RUNNER_STORE": "/srv/demo.rl",
        "EDGEWISE_RUNNER_SCOPE": "/srv/scope.toml",
        "EDGEWISE_RUNNER_MODEL_CACHE": "/srv/models",
        "EDGEWISE_RUNNER_STATE_DIR": "/srv/state",
        "EDGEWISE_RUNNER_TIMEOUT_SECONDS": "75.5",
        "EDGEWISE_RUNNER_MAX_TURNS": "8",
        "EDGEWISE_RUNNER_MAX_CONCURRENT": "2",
        "EDGEWISE_RUNNER_PER_VISITOR_PER_DAY": "3",
        "EDGEWISE_RUNNER_DAILY_RUNS": "40",
        "EDGEWISE_RUNNER_USAGE_STOP": "0.7",
        "EDGEWISE_RUNNER_MAX_QUESTION_CHARS": "200",
        "EDGEWISE_RUNNER_PARALLEL": "off",
        "EDGEWISE_RUNNER_HOST": "127.0.0.2",
        "EDGEWISE_RUNNER_PORT": "9000",
        "EDGEWISE_RUNNER_TRUSTED_PROXIES": "0",
        "EDGEWISE_RUNNER_ALLOWED_ORIGINS": " https://edgewise.example.org/ , https://www.edgewise.example.org",
        "ANTHROPIC_API_KEY": "never read",
    }
    cfg = RunnerConfig.from_env(env)
    assert cfg.claude == Path("/usr/local/bin/claude")
    assert (cfg.model, cfg.effort, cfg.prompt_mode) == ("claude-sonnet-5", "high", "append")
    assert (cfg.relate, cfg.store, cfg.scope_path) == (
        Path("/usr/local/bin/relate"),
        Path("/srv/demo.rl"),
        Path("/srv/scope.toml"),
    )
    assert (cfg.model_cache, cfg.state_dir) == (Path("/srv/models"), Path("/srv/state"))
    assert (cfg.timeout_seconds, cfg.max_turns, cfg.max_concurrent) == (75.5, 8, 2)
    assert (cfg.per_visitor_per_day, cfg.daily_runs, cfg.usage_stop) == (3, 40, 0.7)
    assert (cfg.max_question_chars, cfg.parallel, cfg.host, cfg.port, cfg.trusted_proxies) == (
        200,
        False,
        "127.0.0.2",
        9000,
        0,
    )
    assert cfg.allowed_origins == (
        "https://edgewise-relate.web.app",
        "https://edgewise.example.org",
        "https://www.edgewise.example.org",
    )
    assert RunnerConfig.from_env({}) == RunnerConfig()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("TIMEOUT_SECONDS", "soon"),
        ("TIMEOUT_SECONDS", "0"),
        ("MAX_CONCURRENT", "0"),
        ("MAX_TURNS", "1.5"),
        ("PARALLEL", "maybe"),
        ("EFFORT", "extreme"),
        ("EFFORT", "xhigh"),
        ("EFFORT", "max"),
        ("PROMPT_MODE", "merge"),
        ("USAGE_STOP", "1.2"),
        ("USAGE_STOP", "0"),
        ("MAX_QUESTION_CHARS", "2001"),
        ("MAX_QUESTION_CHARS", "2"),
        ("MODEL", "claude sonnet; rm -rf /"),
        ("MODEL", "claude-opus-5-5"),
        ("MODEL", "claude-haiku-4-5"),
        ("MODEL", "claude-fable-5-2"),
        ("MODEL", "opus"),
        ("MODEL", "sonnet"),
        ("MODEL", "claude-sonnet-"),
        ("MODEL", "claude-sonnet--x"),
        ("MODEL", "claude-sonnet-5-5[1m]"),
        ("ALLOWED_ORIGINS", "http://edgewise.example.org"),
        ("ALLOWED_ORIGINS", "https://edgewise.example.org/path"),
        ("ALLOWED_ORIGINS", "*"),
        ("TRUSTED_PROXIES", "-1"),
    ],
)
def test_a_setting_that_cannot_be_used_is_refused(name: str, value: str) -> None:
    with pytest.raises(ConfigError):
        RunnerConfig.from_env({f"EDGEWISE_RUNNER_{name}": value})


def test_the_runner_runs_sonnet_and_nothing_else() -> None:
    for model in ("claude-sonnet-5-5", "claude-sonnet-5", "claude-sonnet-4-6", "claude-sonnet-4-5-20250929"):
        assert is_sonnet(model)
        assert RunnerConfig(model=model).model == model
    for model in (
        "claude-opus-5-5",
        "claude-opus-4-8",
        "claude-haiku-4-5",
        "opus",
        "opusplan",
        "default",
        "",
    ):
        assert not is_sonnet(model)
        with pytest.raises(ConfigError, match="Sonnet only"):
            RunnerConfig(model=model)


# Launching a side -------------------------------------------------------------------------------------


def test_a_sides_folders_are_its_own(tmp_path: Path) -> None:
    dirs = RunDirs.create(tmp_path / "runs", "r1", "open")
    for d in (dirs.root, dirs.home, dirs.config, dirs.tmp, dirs.work, dirs.server_home):
        assert d.is_dir()
        assert stat.S_IMODE(d.stat().st_mode) == 0o700
    with pytest.raises(FileExistsError):
        RunDirs.create(tmp_path / "runs", "r1", "open")  # a run never reuses a folder
    dirs.remove()
    assert not dirs.root.exists()


def test_the_environment_is_built_from_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-travel")
    dirs = RunDirs.create(tmp_path / "runs", "r1", "scoped")
    assert env_for(dirs, "the-token", "claude-sonnet-5-5") == {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(dirs.home),
        "CLAUDE_CONFIG_DIR": str(dirs.config),
        "TMPDIR": str(dirs.tmp),
        "LANG": "C.UTF-8",
        "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_ERROR_REPORTING": "1",
        "MCP_TIMEOUT": "60000",
        "ANTHROPIC_MODEL": "claude-sonnet-5-5",
        "ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-sonnet-5-5",
        "CLAUDE_CODE_SUBAGENT_MODEL": "claude-sonnet-5-5",
        "CLAUDE_CODE_OAUTH_TOKEN": "the-token",
    }


def test_the_command_line(tmp_path: Path) -> None:
    cfg = RunnerConfig(claude=Path("/opt/claude-code/bin/claude"))
    dirs = RunDirs.create(tmp_path / "runs", "r1", "open")
    assert argv_for(cfg, "open", dirs, "S") == [
        "/opt/claude-code/bin/claude",
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--model",
        "claude-sonnet-5-5",
        "--session-id",
        "S",
        "--no-session-persistence",
        "--restricted",
        "--mcp-config",
        str(dirs.mcp_config),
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


def test_the_side_with_edgewise_has_the_same_command_line_less_the_tool_it_does_not_have(
    tmp_path: Path,
) -> None:
    """The one difference between the two sides' flags: the open side may call its server's tools. The
    side with Edgewise has no server and no tool (``--tools ""`` holds for both), so it allows nothing."""
    cfg = RunnerConfig(claude=Path("/opt/claude-code/bin/claude"))
    runs = tmp_path / "runs"
    o, s = RunDirs.create(runs, "r1", "open"), RunDirs.create(runs, "r1", "scoped")
    opened, scoped = argv_for(cfg, "open", o, "S"), argv_for(cfg, "scoped", s, "S")
    assert opened[opened.index("--mcp-config") + 1] == str(o.mcp_config)
    assert scoped[scoped.index("--mcp-config") + 1] == str(s.mcp_config)  # each side its own config
    i = opened.index("--allowedTools")
    assert opened[i : i + 2] == ["--allowedTools", "mcp__relate"]
    same = [*opened[:i], *opened[i + 2 :]]
    assert [a.replace(str(s.root), str(o.root)) for a in scoped] == same
    assert env_for(o, "t", cfg.model).keys() == env_for(s, "t", cfg.model).keys()


def test_the_mcp_config_is_written_once_and_privately(tmp_path: Path) -> None:
    cfg = RunnerConfig()
    sides: list[tuple[Side, Path | None, list[str]]] = [
        ("open", tmp_path / "open.rl", ["relate"]),
        ("scoped", None, []),
    ]
    for side, store, servers in sides:
        dirs = RunDirs.create(tmp_path / "runs", "r1", side)
        write_mcp_config(cfg, side, dirs, store=store)
        assert stat.S_IMODE(dirs.mcp_config.stat().st_mode) == 0o600
        assert list(json.loads(dirs.mcp_config.read_text())["mcpServers"]) == servers
        with pytest.raises(FileExistsError):
            write_mcp_config(cfg, side, dirs, store=store)
    with pytest.raises(ValueError, match="the open side needs its store"):
        prepare_launch(cfg, "open", RunDirs.create(tmp_path / "runs", "r2", "open"), "t", store=None)


def test_the_side_with_edgewise_starts_no_server(tmp_path: Path) -> None:
    cfg = RunnerConfig()
    dirs = RunDirs.create(tmp_path / "runs", "r1", "scoped")
    launch = prepare_launch(cfg, "scoped", dirs, "t", store=None)
    assert json.loads(dirs.mcp_config.read_text()) == {"mcpServers": {}}
    assert "--allowedTools" not in launch.argv
    assert launch.argv[launch.argv.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in launch.argv
    assert launch.cwd == dirs.work
    assert launch.argv[launch.argv.index("--session-id") + 1] == launch.session_id
    assert launch.env == env_for(dirs, "t", cfg.model)


# The store copies ---------------------------------------------------------------------------------------


def _cfg(tmp_path: Path, store: Path) -> RunnerConfig:
    return RunnerConfig(store=store, state_dir=tmp_path / "state")


def test_the_copies_are_made_checked_and_kept(tmp_path: Path, v2_built: Path) -> None:
    source = tmp_path / "demo-v2.rl"
    shutil.copyfile(v2_built, source)
    link = tmp_path / "demo.rl"
    link.symlink_to(source)  # the published store is a link to the current version
    cfg = _cfg(tmp_path, link)
    digest = file_sha256(source)
    prepared = prepare(cfg)
    assert prepared.source == source.resolve()
    assert prepared.digest == digest
    assert prepared.open_store.parent == cfg.stores_dir / digest[:16]
    assert prepared.boundary["region"].startswith("v2-crew@")
    assert prepared.boundary["private_inside"] == 0
    assert prepared.boundary["unknown"] == 0
    assert file_sha256(prepared.open_store) == digest  # Relate's side reads the store as published
    assert file_sha256(prepared.scoped_store) != digest  # the crew region is written into this one
    assert file_sha256(source) == digest  # the published store is never written
    for f in (prepared.open_store, prepared.scoped_store):
        assert stat.S_IMODE(f.stat().st_mode) == 0o440
    assert "Ticket:LDR-13" in prepared.catalog.private
    marker = prepared.open_store.parent / "ready.json"
    assert json.loads(marker.read_text())["digest"] == digest

    made = marker.stat().st_mtime_ns
    again = prepare(cfg)  # the same store version: the same copies, not made again
    assert again.open_store == prepared.open_store
    assert marker.stat().st_mtime_ns == made

    # A new store version gets new copies, and the old ones go. (Writing a region into a copy of the
    # world makes another version of it: the same items, another digest.)
    newer = tmp_path / "demo-v2-b.rl"
    shutil.copyfile(v2_built, newer)
    grant_for_store(
        Home(tmp_path / "h"), newer, agent="crew", scope_path=cfg.scope_path, ttl_seconds=60, brief=True
    )
    assert file_sha256(newer) != digest
    link.unlink()
    link.symlink_to(newer)
    moved = prepare(cfg)
    assert moved.boundary["private_inside"] == 0
    assert moved.open_store.parent != prepared.open_store.parent
    assert not prepared.open_store.parent.exists()
    assert [p.name for p in cfg.stores_dir.iterdir()] == [moved.digest[:16]]


def test_a_region_with_a_private_item_in_it_keeps_the_runner_from_going_live(
    tmp_path: Path, doctored_store_path: Path
) -> None:
    cfg = _cfg(tmp_path, doctored_store_path)
    with pytest.raises(PrepareError, match=r"1 private node\(s\) \(Ticket:LDR-13\)"):
        prepare(cfg)
    assert list(cfg.stores_dir.iterdir()) == []  # nothing half-made is left to be reused


def test_no_store_no_scope(tmp_path: Path, v2_built: Path) -> None:
    with pytest.raises(PrepareError, match="no demo store"):
        prepare(_cfg(tmp_path, tmp_path / "missing.rl"))
    with pytest.raises(PrepareError, match="no crew scope"):
        prepare(_cfg(tmp_path, v2_built).with_(scope=tmp_path / "missing.toml"))


def test_each_run_gets_its_own_grant(tmp_path: Path, v2_built: Path) -> None:
    source = tmp_path / "demo-v2.rl"
    shutil.copyfile(v2_built, source)
    cfg = _cfg(tmp_path, source)
    prepared = prepare(cfg)
    one = issue_grant(cfg, prepared.scoped_store, tmp_path / "run-1" / "edgewise-home")
    two = issue_grant(cfg, prepared.scoped_store, tmp_path / "run-2" / "edgewise-home")
    assert one.is_file()
    assert two.is_file()
    assert one.is_relative_to(tmp_path / "run-1")
    assert two.is_relative_to(tmp_path / "run-2")
    assert one.read_bytes() != two.read_bytes()
    assert file_sha256(prepared.open_store) == prepared.digest  # issuing never touches the open copy


# The command line -----------------------------------------------------------------------------------


def test_check_prints_no_secret(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sekret-token-value")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sekret-api-key")
    cfg = RunnerConfig(
        claude=tmp_path / "no-claude",
        relate=tmp_path / "no-relate",
        store=tmp_path / "no.rl",
        state_dir=tmp_path,
    )
    assert check(cfg) == 1
    out = capsys.readouterr().out
    assert "sekret" not in out
    assert "ok  sign-in token: present (not shown)" in out
    assert "ANTHROPIC_API_KEY is set; it is never passed on" in out
    assert "NO  claude: missing at" in out
    assert "origins: https://edgewise-relate.web.app" in out


def test_the_command_line_says_how_to_use_it(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["serve", "extra"]) == 2
    assert main([]) == 2
    assert "python -m edgewise.runner serve" in capsys.readouterr().err


def test_a_bad_setting_stops_the_command(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EDGEWISE_RUNNER_PORT", "eighty")
    assert main(["check"]) == 2
    assert "bad setting" in capsys.readouterr().err


def test_a_shell_run_leaves_the_services_runs_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`once` may run beside the serving service (the VM-day smoke test): it must not take the folders of
    a visitor's run in flight for a crash's leftovers. Only the service, at its start, clears those."""
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    prepared = SimpleNamespace(source=Path("demo-v2.rl"), digest="0" * 64)  # stands in for the copies
    monkeypatch.setattr(runner_main, "prepare", lambda _cfg: prepared)
    monkeypatch.setattr(Runner, "warm", lambda _self: None)  # no model to load for a stand-in
    cfg = RunnerConfig(state_dir=tmp_path / "state")
    in_flight = cfg.runs_dir / "a-visitors-run-open" / "home"
    in_flight.mkdir(parents=True)
    assert once(cfg, "Which tickets is QRY-49 blocked by?") == 1  # no token here: refused, not run
    assert "refused: not_live" in capsys.readouterr().err
    assert in_flight.is_dir()
    runner, _admission = build(cfg)
    ready(runner, clear=False)
    assert in_flight.is_dir()
    assert runner.prepared is prepared
    ready(runner)  # the service starting: what is there now was left by a crash
    assert not in_flight.parent.exists()


def test_the_brief_s_model_is_loaded_before_the_runner_goes_live(
    tmp_path: Path, v2_built: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "demo-v2.rl"
    shutil.copyfile(v2_built, source)
    runner, _admission = build(_cfg(tmp_path, source))
    warmed: list[Path] = []
    monkeypatch.setattr(runner.briefer, "warm", lambda _cfg, store: warmed.append(store))
    ready(runner, clear=False)
    assert runner.prepared is not None
    assert warmed == [runner.prepared.scoped_store]  # the copy with the crew region, the brief's own
    assert runner.not_live_reason is None


def test_a_brief_that_cannot_be_built_keeps_the_runner_from_going_live(
    tmp_path: Path, v2_built: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    source = tmp_path / "demo-v2.rl"
    shutil.copyfile(v2_built, source)
    runner, _admission = build(_cfg(tmp_path, source))

    def broken(_cfg: RunnerConfig, _store: Path) -> None:
        raise OSError("model files missing")

    monkeypatch.setattr(runner.briefer, "warm", broken)
    ready(runner, clear=False)
    assert runner.prepared is None
    assert runner.why_not_live() in (
        "Claude Code is not signed in on the server.",  # no token in the test's environment
        "The Edgewise brief cannot be built on the server.",
    )
    assert runner.not_live_reason == "The Edgewise brief cannot be built on the server."
    assert "did not load" in caplog.text


def test_check_names_the_brief_s_embedding_model(
    tmp_path: Path, v2_built: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = RunnerConfig(
        claude=tmp_path / "no-claude", relate=tmp_path / "no-relate", store=v2_built, state_dir=tmp_path
    )
    check(cfg)
    out = capsys.readouterr().out
    line = next(x for x in out.splitlines() if "embedding model" in x)
    assert line.startswith("ok  embedding model: edgewise/hash-v1")  # world v2's hashed vectors
