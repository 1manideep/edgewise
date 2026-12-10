"""The ``relate`` command line tool, at the version of the ``relate-db`` library Edgewise runs.

Edgewise compacts the stores it builds with ``relate clone`` (``demo.worlds.compact``, ``tiles_build``).
A store a CLI writes has that CLI's file format, and Relate 1.5.0 cannot read a store Relate 1.6.0 has
written ("unsupported snapshot version 9"), so a clone is made only by a CLI whose version is exactly the
library's: a store is never handed to a different Relate than the one that opens it.

``pip install`` brings the library only. The CLI comes from Relate's official installer, which checks a
signed SHA256SUMS before it installs anything: into ``~/.local/bin``, or into the bench's tools folder
with ``edgewise bench install-relate``. ``EDGEWISE_RELATE`` names one anywhere else.
"""

from __future__ import annotations

import importlib.metadata
import os
import re
import shutil
import subprocess
from pathlib import Path

BENCH_RELATE = Path(".bench-tools/home/.local/bin/relate")  # where edgewise bench install-relate puts it
_VERSION = re.compile(r"Relate v(\d+\.\d+\.\d+)")


def library_version() -> str:
    """The version of the ``relate-db`` package this process imports, such as ``1.6.0``."""
    return importlib.metadata.version("relate-db")


def cli_env(binary: Path) -> dict[str, str]:
    """A small environment for running ``binary``: the bench's own HOME for the bench's copy, no
    telemetry."""
    home = binary.parents[2] if binary == BENCH_RELATE.resolve() else Path.home()
    return {
        "HOME": str(home),
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "RELATE_TELEMETRY": "0",
        "DO_NOT_TRACK": "1",
    }


def cli_version(binary: Path) -> str | None:
    """The version ``binary --version`` reports, or None when it does not run or says no version."""
    try:
        out = subprocess.run(  # noqa: S603 - a relate binary, asked for its version
            [str(binary), "--version"], env=cli_env(binary), capture_output=True, text=True, timeout=60
        )
    except (OSError, subprocess.SubprocessError):
        return None
    found = _VERSION.search(out.stdout)
    return found.group(1) if found else None


def relate_cli() -> Path | None:
    """A ``relate`` CLI of the library's version, if one is here: ``EDGEWISE_RELATE`` when it is set
    (and then no other), else the bench's (``edgewise bench install-relate``), else ``relate`` on PATH.
    None when none of them is that version."""
    named = os.environ.get("EDGEWISE_RELATE")
    places = [named] if named else [str(BENCH_RELATE), shutil.which("relate")]
    want = library_version()
    for found in places:
        if found is None or not Path(found).is_file():
            continue
        binary = Path(found).resolve()
        if cli_version(binary) == want:
            return binary
    return None


__all__ = ["BENCH_RELATE", "cli_env", "cli_version", "library_version", "relate_cli"]
