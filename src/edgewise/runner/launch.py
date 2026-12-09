"""How one side of one question is started: its folders, its MCP config, its command and environment.

Fresh session, every time. Each side of each question is its own ``claude -p`` process, and nothing of
one reaches another:

  * a new run folder (``<state>/runs/<run>-<side>``, 0700) holding the process's HOME, CLAUDE_CONFIG_DIR,
    TMPDIR and an empty working folder (its cwd), all deleted when the side ends;
  * ``--no-session-persistence`` and a new ``--session-id``: no transcript is written, none can be resumed,
    and ``--continue`` or ``--resume`` is never passed;
  * ``--restricted``: no user, project or local settings file is read, no plugin starts; the empty HOME
    and working folder mean there is no CLAUDE.md, no memory and no settings to find anyway;
  * ``--strict-mcp-config`` with the run's own ``--mcp-config`` and ``--tools ""`` (no built-in tool at
    all). The side without Edgewise has one server there, Relate's, and ``--allowedTools mcp__relate``:
    it can call that server's tools and nothing else. The side with Edgewise has an empty server list
    and no tool at all, as bench arm P had none: its brief comes with the question (attach.py);
  * ``--permission-mode dontAsk --permission-prompts none``: anything not allowed is denied, never asked;
  * the environment is built from nothing: PATH, the run's own folders, LANG, three switches that stop
    update checks and other background traffic, and the sign-in token. No other variable of the service
    reaches Claude Code, and ANTHROPIC_API_KEY never does.

The sign-in is the long-lived token ``claude setup-token`` prints for a subscription, passed as
``CLAUDE_CODE_OAUTH_TOKEN``. Nothing is copied from a signed-in machine's config folder: a copied
refresh token would be rotated by the first run and break the next.

The question goes to stdin, never on the command line (where ``ps`` would show it); on the side with
Edgewise, the brief rides after it there, as arm P attached it.
"""

from __future__ import annotations

import json
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from ..bench.v2 import BASE_PROMPT
from .config import TOKEN_ENV, RunnerConfig

Side = Literal["open", "scoped"]
SIDES: Final[tuple[Side, Side]] = ("open", "scoped")
# Each side's MCP server. The side with Edgewise has none: its brief is attached to the question.
SERVER: Final[dict[Side, str | None]] = {"open": "relate", "scoped": None}
# What each side is linked to, as the page names it (the example runs' own words, site/tools).
LINK: Final[dict[Side, str]] = {
    "open": "Relate\u2019s own MCP server, the whole store",
    "scoped": "Edgewise, the brief comes with the question",
}
SYSTEM_PATH: Final = "/usr/local/bin:/usr/bin:/bin"


@dataclass(frozen=True)
class RunDirs:
    """One side's folders. ``root`` and everything in it is removed when the side ends."""

    root: Path

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def config(self) -> Path:
        return self.root / "claude-config"

    @property
    def tmp(self) -> Path:
        return self.root / "tmp"

    @property
    def work(self) -> Path:
        return self.root / "work"

    @property
    def mcp_config(self) -> Path:
        return self.root / "mcp.json"

    @property
    def edgewise_home(self) -> Path:
        """The scoped side's Edgewise home: its grant, its agent key, its audit log (the brief's receipt)."""
        return self.root / "edgewise-home"

    @property
    def server_home(self) -> Path:
        """HOME for the side's MCP server process (Relate keeps its own files under HOME)."""
        return self.root / "server-home"

    @classmethod
    def create(cls, runs_dir: Path, run_id: str, side: Side) -> RunDirs:
        runs_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        root = runs_dir / f"{run_id}-{side}"
        root.mkdir(mode=0o700)  # a new run never reuses a folder: an existing one is an error
        dirs = cls(root)
        for d in (dirs.home, dirs.config, dirs.tmp, dirs.work, dirs.server_home):
            d.mkdir(mode=0o700)
        return dirs

    def remove(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


@dataclass(frozen=True)
class Launch:
    """Everything needed to start one side but what goes to stdin: argv, env and cwd."""

    side: Side
    argv: list[str]
    env: dict[str, str]
    cwd: Path
    session_id: str


def mcp_server(cfg: RunnerConfig, dirs: RunDirs, *, store: Path) -> dict[str, Any]:
    """Relate's own MCP server for the side without Edgewise, as Claude Code's --mcp-config reads it."""
    return {
        "type": "stdio",
        "command": str(cfg.relate),
        "args": ["serve", "--database", str(store), "--mcp", "stdio", "--read-only", "--safe"],
        # Relate's own telemetry off (its opt-out, relate-feedback opt_out.rs): no background traffic.
        "env": {"HOME": str(dirs.server_home), "PATH": "/usr/bin:/bin", "DO_NOT_TRACK": "1"},
    }


def write_mcp_config(cfg: RunnerConfig, side: Side, dirs: RunDirs, *, store: Path | None) -> None:
    """The side's own MCP config: Relate's server for the open side, no server at all for the scoped side."""
    servers: dict[str, Any] = {}
    name = SERVER[side]
    if name is not None:
        if store is None:
            raise ValueError("the open side needs its store")
        servers[name] = mcp_server(cfg, dirs, store=store)
    fd = os.open(dirs.mcp_config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"mcpServers": servers}, f, indent=1)


def argv_for(cfg: RunnerConfig, side: Side, dirs: RunDirs, session_id: str) -> list[str]:
    server = SERVER[side]
    argv = [
        str(cfg.claude),
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--model",
        cfg.model,
        "--session-id",
        session_id,
        "--no-session-persistence",
        "--restricted",
        "--mcp-config",
        str(dirs.mcp_config),
        "--strict-mcp-config",
        "--tools",
        "",
    ]
    if server is not None:  # the side with Edgewise has no tool to allow
        argv += ["--allowedTools", f"mcp__{server}"]
    argv += [
        "--permission-mode",
        "dontAsk",
        "--permission-prompts",
        "none",
        "--disable-slash-commands",
        "--no-chrome",
    ]
    if cfg.effort:
        argv += ["--effort", cfg.effort]
    argv += ["--system-prompt" if cfg.prompt_mode == "replace" else "--append-system-prompt", BASE_PROMPT]
    return argv


def env_for(dirs: RunDirs, token: str, model: str) -> dict[str, str]:
    """The whole environment of one side, built from nothing."""
    return {
        "PATH": SYSTEM_PATH,
        "HOME": str(dirs.home),
        "CLAUDE_CONFIG_DIR": str(dirs.config),
        "TMPDIR": str(dirs.tmp),
        "LANG": "C.UTF-8",
        "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_ERROR_REPORTING": "1",
        # How long Claude Code waits for an MCP server to start. Only the open side has one now; the value
        # is kept so that side is launched exactly as before, and both sides keep one environment.
        "MCP_TIMEOUT": "60000",
        # Sonnet only, also where Claude Code picks a model itself: the opus alias and any subagent
        # resolve to the run's own model (config.py refuses anything but Sonnet).
        "ANTHROPIC_MODEL": model,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
        "CLAUDE_CODE_SUBAGENT_MODEL": model,
        TOKEN_ENV: token,
    }


def prepare_launch(cfg: RunnerConfig, side: Side, dirs: RunDirs, token: str, *, store: Path | None) -> Launch:
    """``store`` is the open side's copy; the scoped side starts no server, so it has none."""
    write_mcp_config(cfg, side, dirs, store=store)
    session_id = str(uuid.uuid4())
    return Launch(
        side, argv_for(cfg, side, dirs, session_id), env_for(dirs, token, cfg.model), dirs.work, session_id
    )
