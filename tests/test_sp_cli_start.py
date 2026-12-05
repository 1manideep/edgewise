"""The CLI starts without the MCP client.

``edgewise`` registers the bench commands at start, and ``commands_run_v2`` imported ``arm_relate`` for one
default path, and with it the MCP client and the bench arms: about 0.25 s of every command, ``edgewise
who-can-see`` in the README among them. ``edgewise demo`` imports the client when it serves.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from typer.testing import CliRunner

import edgewise.embed
from edgewise.bench import arm_relate, commands_run_v2
from edgewise.cli import app


def test_the_cli_starts_without_the_mcp_client_or_the_bench_arms() -> None:
    probe = (
        "import sys, edgewise.cli; "
        "print(sorted(m for m in sys.modules if m == 'mcp' or m.startswith(('mcp.', 'edgewise.bench.arm'))))"
    )
    env = {**os.environ, "PYTHONPATH": str(Path(edgewise.embed.__file__).parents[1])}
    out = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True, env=env
    ).stdout
    assert out.strip() == "[]"


def test_the_bench_tools_folder_is_arm_relates() -> None:
    assert commands_run_v2.DEFAULT_TOOLS == arm_relate.DEFAULT_TOOLS


def test_the_bench_commands_are_still_all_there() -> None:
    result = CliRunner().invoke(app, ["bench", "--help"])
    assert result.exit_code == 0, result.output
    for command in ("install-relate", "run-v2", "score-v2", "check-v2"):
        assert command in result.output
