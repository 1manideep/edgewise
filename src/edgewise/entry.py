"""The ``edgewise`` command's entry: ``brief-hook`` tries its quick path first (hookfast.py), before the
command line and everything it imports are loaded; every other command, and any hook prompt the quick
path does not answer, runs the full command line (cli.py)."""

from __future__ import annotations

import sys


def main() -> None:
    if sys.argv[1:2] == ["brief-hook"]:
        from .hookfast import run

        status = run(sys.argv[2:])
        if status is not None:
            sys.exit(status)
    from .cli import app

    app(prog_name="edgewise")
