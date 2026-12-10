"""Time the README's "Try it" from a fresh clone, phase by phase, as a judge meets it.

    python3 scripts/time_first_run.py --work <new folder> --installer readme --path-extra <folder with uv>
    python3 scripts/time_first_run.py --work <new folder> --installer uv-run --uv <path to uv>
    python3 scripts/time_first_run.py --work <new folder> --installer pip --python python3.13

Each run makes a new clone (over ``file://``, so git packs it as it would from a server), a new virtual
environment and its own ``HOME`` (``--home``, default ``<work>/home``). With a new ``HOME`` the pip or uv
cache, the uv-managed Pythons, the embedding-model cache and the world all start empty: that is "cold".
Pass the ``HOME`` of an earlier run to time the same steps "warm". ``PATH`` is cut to the system's own
folders plus ``--path-extra``, so a macOS run sees the system ``python3`` (3.9) unless a folder is added.

Installers:
  readme  the clone's own README "Try it" block, word for word, one line per phase, each in a new bash
          that has sourced ``.venv/bin/activate`` once it exists (as the judge's terminal has). Its first
          line, ``git clone ... && cd edgewise``, is the run's clone (from ``--repo``, the public
          repository can be older); its last, ``edgewise demo``, gets ``--port`` and ``--no-open``
  pip     ``<python> -m venv .venv``, ``.venv/bin/pip install -e .``, ``.venv/bin/edgewise demo``
  uv      ``uv venv --python 3.13``, ``uv pip install -e .``, ``.venv/bin/edgewise demo``
  uv-run  ``uv run --python 3.13 edgewise demo``: venv, install and demo in one command
          (both take their Python from ``--uv-python``, default 3.13)

The demo phase ends when both MCP links have answered the README's question (which tickets block
QRY-49?) through the virtual environment's own MCP client; the scoped link is also asked ``brief`` when
it offers it. Every console line of the demo is kept with its second, so the phases inside it (model
download, world build, seeding) can be read off. Results go to ``<work>/timing.json`` (and ``--out``).
Each number is the wall clock of one run on one machine: say which machine, and its load.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

QUESTION = "Which tickets is QRY-49 blocked by?"
GIT = shutil.which("git") or "/usr/bin/git"
SYSTEM_PATH = ["/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]


def load() -> str:
    """The machine's load averages, as ``uptime`` prints them."""
    out = subprocess.run(["/usr/bin/uptime"], capture_output=True, text=True, check=False).stdout.strip()
    found = re.search(r"load averages?: (.*)$", out)
    return found.group(1) if found else out


# The README's heading for the four lines: "Setup and run" since Dec 9, "Try it" before.
HEADINGS = ("Setup and run", "Try it")


def try_it(readme: Path) -> list[str]:
    """The commands of the README's "Setup and run" (earlier "Try it"): the lines of the first bash block
    under that heading."""
    text = readme.read_text(encoding="utf-8")
    found, section = "", ""
    for heading in HEADINGS:
        _, found, section = text.partition(f"\n## {heading}\n")
        if found:
            break
    block = re.search(r"```bash\n(.*?)```", section, re.DOTALL) if found else None
    if block is None:
        raise SystemExit(f"{readme} has no bash block under ## {' or ## '.join(HEADINGS)}")
    lines = [line.strip() for line in block.group(1).splitlines() if line.strip()]
    if not re.fullmatch(r"git clone \S+ && cd edgewise", lines[0]) or lines[-1] != "edgewise demo":
        raise SystemExit(f"{readme}'s Try it no longer starts with git clone and ends with edgewise demo")
    return lines


ACTIVATE = "if [ -f .venv/bin/activate ]; then source .venv/bin/activate; fi"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class Run:
    """One timed run: its environment, its phases and every line it kept."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.work: Path = args.work.resolve()
        self.home: Path = (args.home or self.work / "home").resolve()
        self.clone = self.work / "edgewise"
        self.phases: list[dict[str, Any]] = []
        self.lines: list[tuple[float, str, str]] = []  # (seconds since the demo started, phase, line)
        system = [f for f in SYSTEM_PATH if not (args.bare_path and f == "/usr/local/bin")]
        folders = [str(Path(p).resolve()) for p in args.path_extra] + system
        self.env = {
            "HOME": str(self.home),
            "PATH": os.pathsep.join(folders),
            "LANG": os.environ.get("LANG", "en_US.UTF-8"),
            "TERM": "dumb",
            "TMPDIR": str(self.work / "tmp"),
        }

    def phase(self, name: str, command: list[str], cwd: Path) -> float:
        """Run one command to the end; keep each output line with its second, the load before it, and
        its exit."""
        before = load()
        started = time.monotonic()
        proc = subprocess.Popen(  # noqa: S603 - the run's own commands
            command, cwd=cwd, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        assert proc.stdout is not None
        kept = []
        for line in proc.stdout:
            kept.append(line.rstrip("\n"))
            self.lines.append((time.monotonic() - started, name, kept[-1]))
        proc.wait()
        took = time.monotonic() - started
        self.phases.append(
            {"phase": name, "command": " ".join(command), "seconds": round(took, 1), "load_before": before}
        )
        print(f"{took:8.1f} s  {name}", flush=True)
        if proc.returncode != 0:
            print("\n".join(kept[-30:]), file=sys.stderr)
            raise SystemExit(f"{name} failed with exit {proc.returncode}")
        return took

    def demo(self, command: list[str], run: str = "first run") -> None:
        """Start the demo, read its console with times, and stop it once both links have answered."""
        port = free_port()
        base = f"http://127.0.0.1:{port}"
        before = load()
        started = time.monotonic()
        proc = subprocess.Popen(  # noqa: S603 - the run's own commands
            [*command, "--port", str(port), "--no-open"],
            cwd=self.clone,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )

        def read() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                self.lines.append((time.monotonic() - started, f"demo, {run}", line.rstrip("\n")))

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            ui = self._wait_ui(base, proc, started)
            probe = subprocess.run(  # noqa: S603 - the venv's Python, this script
                [
                    str(self.clone / ".venv" / "bin" / "python"),
                    str(Path(__file__).resolve()),
                    "--probe",
                    base,
                ],
                cwd=self.clone,
                env=self.env,
                capture_output=True,
                text=True,
                check=False,
                timeout=300,
            )
            answered = time.monotonic() - started
        finally:
            os.killpg(proc.pid, signal.SIGINT)
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
            reader.join(timeout=5)
        if probe.returncode != 0:
            raise SystemExit(f"the MCP probe failed: {probe.stdout}{probe.stderr}")
        result = json.loads(probe.stdout.strip().splitlines()[-1])
        self.phases.append(
            {
                "phase": f"demo: {run}, until the UI answers",
                "command": " ".join(command),
                "seconds": round(ui, 1),
                "load_before": before,
            }
        )
        self.phases.append(
            {
                "phase": f"demo: {run}, until both MCP links answered",
                "seconds": round(answered, 1),
                "probe": result,
            }
        )
        print(f"{ui:8.1f} s  demo ({run}), until the UI answers", flush=True)
        print(f"{answered:8.1f} s  demo ({run}), until both MCP links answered: {result}", flush=True)

    def _wait_ui(self, base: str, proc: subprocess.Popen[str], started: float) -> float:
        while True:
            if proc.poll() is not None:
                tail = "\n".join(line for _, _, line in self.lines[-30:])
                raise SystemExit(f"edgewise demo exited {proc.returncode} before it served:\n{tail}")
            try:
                with urllib.request.urlopen(base + "/", timeout=2) as r:  # noqa: S310 - our own localhost
                    if r.status == 200:
                        return time.monotonic() - started
            except OSError:
                pass
            if time.monotonic() - started > self.args.limit:
                raise SystemExit(f"edgewise demo did not answer within {self.args.limit:.0f} s")
            time.sleep(0.2)

    def go(self) -> dict[str, Any]:
        a = self.args
        (self.work / "tmp").mkdir(parents=True, exist_ok=True)
        self.home.mkdir(parents=True, exist_ok=True)
        uv = str(Path(a.uv).resolve()) if a.uv else "uv"
        self.phase(
            "git clone",
            [GIT, "clone", "--quiet", "--branch", a.ref, f"file://{a.repo}", str(self.clone)],
            self.work,
        )
        venv_bin = self.clone / ".venv" / "bin"
        demo = [str(venv_bin / "edgewise"), "demo"]
        if a.installer == "readme":
            lines = try_it(self.clone / "README.md")
            for line in lines[1:-1]:
                self.phase(line, ["/bin/bash", "-c", f"set -e\n{ACTIVATE}\n{line}"], self.clone)
            demo = ["/bin/bash", "-c", f'{ACTIVATE}\nexec {lines[-1]} "$@"', "bash"]
        elif a.installer == "pip":
            self.phase("venv", [a.python, "-m", "venv", ".venv"], self.clone)
            self.phase("pip install -e .", [str(venv_bin / "pip"), "install", "-e", "."], self.clone)
        elif a.installer == "uv":
            self.phase(f"uv venv --python {a.uv_python}", [uv, "venv", "--python", a.uv_python], self.clone)
            flags = ["--compile-bytecode"] if a.compile_bytecode else []
            name = " ".join(["uv pip install", *flags, "-e ."])
            self.phase(name, [uv, "pip", "install", *flags, "-e", "."], self.clone)
        else:
            demo = [uv, "run", "--python", a.uv_python, "edgewise", "demo"]
        self.demo(demo)
        total = sum(p["seconds"] for p in self.phases if not p["phase"].endswith("until the UI answers"))
        if a.again:
            self.demo(demo, "second run")
        python = subprocess.run(  # noqa: S603 - the venv's Python
            [str(venv_bin / "python"), "--version"], capture_output=True, text=True, check=False, env=self.env
        ).stdout.strip()
        report = {
            "installer": a.installer,
            "uv_python": a.uv_python if a.installer in ("uv", "uv-run") else None,
            "ref": a.ref,
            "commit": subprocess.run(  # noqa: S603
                [GIT, "rev-parse", "HEAD"], cwd=self.clone, capture_output=True, text=True, check=False
            ).stdout.strip(),
            "home": "reused (warm)" if a.home else "new (cold)",
            "venv_python": python,
            "machine": f"{platform.machine()}, {platform.system()} {platform.release()}, "
            f"{os.cpu_count()} cores",
            "load_at_end": load(),
            "total_seconds_to_first_mcp_answer": round(total, 1),
            "phases": self.phases,
            "console": [{"t": round(t, 2), "phase": ph, "line": line} for t, ph, line in self.lines],
        }
        print(f"{total:8.1f} s  total, from git clone to both MCP links answering", flush=True)
        return report


async def probe(base: str) -> dict[str, Any]:
    """Ask both links which tickets block QRY-49 (find, then walk BLOCKS), and the scoped link ``brief``
    when it offers it. Returns each link's blockers and the seconds each took."""
    from mcp import Client  # the virtual environment's own client

    out: dict[str, Any] = {}
    for link in ("scoped", "open"):
        started = time.monotonic()
        async with Client(f"{base}/mcp/{link}") as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            found = await client.call_tool("find", {"text": "QRY-49"})
            text = "\n".join(getattr(c, "text", "") for c in found.content)
            session = re.match(r"session (\S+)\.", text)
            args: dict[str, Any] = {"node": "Ticket:QRY-49", "types": ["BLOCKS"]}
            if session:
                args["session"] = session.group(1)
            walked = await client.call_tool("walk", args)
            text = "\n".join(getattr(c, "text", "") for c in walked.content)
            blockers = sorted(set(re.findall(r"<-BLOCKS- Ticket:([A-Z]+-\d+)", text)))
            entry: dict[str, Any] = {"tools": sorted(tools), "blocked_by": blockers}
            if link == "scoped" and "brief" in tools:
                briefed = await client.call_tool("brief", {"question": QUESTION})
                entry["brief_chars"] = sum(len(getattr(c, "text", "")) for c in briefed.content)
            entry["seconds"] = round(time.monotonic() - started, 2)
            out[link] = entry
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--probe", help=argparse.SUPPRESS)  # internal: run with the venv's Python
    ap.add_argument("--work", type=Path, help="A new, empty folder for this run.")
    ap.add_argument("--home", type=Path, help="HOME for the run (default <work>/home: cold caches).")
    ap.add_argument(
        "--repo", type=Path, default=Path(__file__).resolve().parents[1], help="Repository to clone."
    )
    ap.add_argument("--ref", default="HEAD", help="Branch to clone (default: the repository's HEAD branch).")
    ap.add_argument("--installer", choices=("readme", "pip", "uv", "uv-run"), default="readme")
    ap.add_argument(
        "--python", default="python3", help="Python that makes the pip venv (found on the run's PATH)."
    )
    ap.add_argument("--uv", help="The uv binary (default: uv on the run's PATH).")
    ap.add_argument(
        "--uv-python", default="3.13", help="Python for the uv and uv-run installers (default 3.13)."
    )
    ap.add_argument("--path-extra", action="append", default=[], help="A folder put before the system PATH.")
    ap.add_argument(
        "--again", action="store_true", help="Then time a second edgewise demo in the same clone."
    )
    ap.add_argument(
        "--bare-path",
        action="store_true",
        help="Leave /usr/local/bin off PATH, as on a Mac whose only python3 is the system's 3.9.",
    )
    ap.add_argument(
        "--compile-bytecode",
        action="store_true",
        help="With --installer uv: uv pip install --compile-bytecode, as pip does by default.",
    )
    ap.add_argument("--limit", type=float, default=1800.0, help="Seconds the demo may take to serve.")
    ap.add_argument("--out", type=Path, help="Also write the JSON here.")
    a = ap.parse_args()
    if a.probe:
        print(json.dumps(asyncio.run(probe(a.probe))))
        return
    if a.work is None:
        ap.error("--work is required")
    if a.work.exists() and any(a.work.iterdir()):
        ap.error(f"{a.work} is not empty")
    if a.ref == "HEAD":
        a.ref = subprocess.run(  # noqa: S603
            [GIT, "branch", "--show-current"], cwd=a.repo, capture_output=True, text=True, check=True
        ).stdout.strip()
    a.repo = a.repo.resolve()
    report = Run(a).go()
    text = json.dumps(report, indent=2) + "\n"
    (a.work / "timing.json").write_text(text, encoding="utf-8")
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
