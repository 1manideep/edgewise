"""Time the Claude Code prompt hook as Claude Code runs it, in two checkouts, with the demo up and down.

For each checkout (``--tree label=path``, each with its own copy of the store at ``data/demo-v2.rl``):
start ``edgewise demo`` on a port of its own, run ``edgewise install claude-code`` into a new project
folder (no ``claude`` on PATH, so it writes ``.mcp.json``), read the hook command it wrote, then run that
command once per prompt, a new process each time, the event's JSON on stdin, through ``/bin/sh -c`` from
the project folder, as Claude Code does. First with the demo running, then again after it stopped. Each
condition starts with two prompts that are not counted (one of each kind), so a first run that builds
something is reported apart. Every run records its wall time, the load average and the core count.
Every checkout issues the hook's grant from the same region (``--grant-scope``, default the crew region
that ``install claude-code`` uses now), so the checkouts do the same work and their outputs can be compared
byte for byte.

    python scripts/hook_latency.py --tree before=/tmp/ew-before --tree after=. --port 7610 \\
        --out bench/results/hook-latency-2026-12-10

It writes ``raw.jsonl`` (one line per run), ``outputs.json`` (each naming prompt's output per checkout
and condition) and ``summary.json``, and prints the table. Run it from any folder; each checkout's code is
put first on PYTHONPATH for its own commands.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shlex
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROMPTS = HERE.parent / "bench" / "results" / "hook-latency-2026-12-10" / "prompts.json"
WARMUP = {"names_nothing": "Tidy up the imports in main.py", "names_something": "What blocks QRY-112?"}


def p95(values: list[float]) -> float:
    """Nearest rank."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def answers(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def tree_env(tree: Path, home: Path) -> dict[str, str]:
    """The environment a checkout's commands run in: its code first, no ``claude`` on PATH."""
    path = os.pathsep.join([str(Path(sys.executable).parent.parent / "nobin"), "/usr/bin", "/bin"])
    env = {k: v for k, v in os.environ.items() if not k.startswith("EDGEWISE_")}
    env.update({"PYTHONPATH": str(tree / "src"), "PATH": path, "EDGEWISE_HOME": str(home)})
    return env


def start_demo(tree: Path, home: Path, port: int, log: Path) -> subprocess.Popen[bytes]:
    cmd = [sys.executable, "-m", "edgewise", "demo", "--port", str(port), "--no-open"]
    cmd += ["--store", str(tree / "data" / "demo-v2.rl")]
    proc = subprocess.Popen(  # noqa: S603 - our own command
        cmd, cwd=tree, env=tree_env(tree, home), stdout=log.open("wb"), stderr=subprocess.STDOUT
    )
    deadline = time.monotonic() + 900
    while not answers(port):
        if proc.poll() is not None or time.monotonic() > deadline:
            raise SystemExit(f"the demo in {tree} did not start; see {log}")
        time.sleep(0.5)
    return proc


def stop_demo(proc: subprocess.Popen[bytes]) -> None:
    proc.send_signal(signal.SIGINT)
    try:
        proc.wait(timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def install(tree: Path, home: Path, project: Path, port: int, region: str) -> str:
    cmd = [sys.executable, "-m", "edgewise", "install", "claude-code", "--project", str(project)]
    cmd += ["--url", f"http://127.0.0.1:{port}", "--store", str(tree / "data" / "demo-v2.rl")]
    cmd += ["--grant-scope", region]
    done = subprocess.run(  # noqa: S603 - our own command
        cmd, cwd=tree, env=tree_env(tree, home), capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        raise SystemExit(f"install failed in {tree}: {done.stderr}")
    settings = json.loads((project / ".claude" / "settings.local.json").read_text())
    command: str = settings["hooks"]["UserPromptSubmit"][-1]["hooks"][0]["command"]
    return command


def run_hook(command: str, project: Path, env: dict[str, str], prompt: str) -> tuple[float, int, str, str]:
    load = os.getloadavg()[0]
    started = time.perf_counter()
    done = subprocess.run(  # noqa: S603 - the hook command the installer wrote
        ["/bin/sh", "-c", command],
        input=json.dumps({"prompt": prompt}),
        text=True,
        capture_output=True,
        cwd=project,
        env=env,
        check=False,
    )
    took = time.perf_counter() - started
    return took, done.returncode, done.stdout, f"{load:.2f}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tree", action="append", required=True, help="label=path of a checkout")
    ap.add_argument("--port", type=int, required=True, help="The first of the ports used, one per tree.")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument(
        "--grant-scope", default="bench/v2/scope-crew.toml", help="The region of every checkout's grant."
    )
    args = ap.parse_args()
    prompts: dict[str, list[str]] = json.loads(PROMPTS.read_text())
    args.out.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    outputs: dict[str, dict[str, str]] = {}
    cores = os.cpu_count()
    with tempfile.TemporaryDirectory(prefix="hook-latency-") as tmp:
        for n, spec in enumerate(args.tree):
            label, _, where = spec.partition("=")
            tree = Path(where).resolve()
            home, project = Path(tmp) / label / "home", Path(tmp) / label / "project"
            project.mkdir(parents=True)
            port = args.port + n
            demo = start_demo(tree, home, port, Path(tmp) / f"{label}-demo.log")
            try:
                command = install(tree, home, project, port, args.grant_scope)
                env = tree_env(tree, home)
                print(f"{label}: {command}", file=sys.stderr)
                for condition in ("demo up", "demo down"):
                    if condition == "demo down":
                        stop_demo(demo)
                    for kind, text in WARMUP.items():
                        took, code, out, load = run_hook(command, project, env, text)
                        rows.append(
                            {"tree": label, "condition": condition, "kind": kind, "warmup": True,
                             "prompt": text, "seconds": round(took, 4), "rc": code, "load1": load,
                             "cores": cores}
                        )  # fmt: skip
                    for kind in ("names_nothing", "names_something"):
                        for text in prompts[kind]:
                            took, code, out, load = run_hook(command, project, env, text)
                            rows.append(
                                {"tree": label, "condition": condition, "kind": kind, "warmup": False,
                                 "prompt": text, "seconds": round(took, 4), "rc": code, "load1": load,
                                 "cores": cores, "attached": bool(out.strip()),
                                 "stdout_sha256": hashlib.sha256(out.encode()).hexdigest()}
                            )  # fmt: skip
                            if kind == "names_something":
                                outputs.setdefault(f"{label} / {condition}", {})[text] = out
            finally:
                if demo.poll() is None:
                    stop_demo(demo)
    with (args.out / "raw.jsonl").open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")
    (args.out / "outputs.json").write_text(json.dumps(outputs, indent=2, ensure_ascii=False) + "\n")
    summary: list[dict[str, Any]] = []
    for spec in args.tree:
        label = spec.partition("=")[0]
        for condition in ("demo up", "demo down"):
            for kind in ("names_nothing", "names_something"):
                picked = [
                    r for r in rows if (r["tree"], r["condition"], r["kind"]) == (label, condition, kind)
                ]
                counted = [r for r in picked if not r["warmup"]]
                times = [r["seconds"] for r in counted]
                loads = [float(r["load1"]) for r in counted]
                warm = [r["seconds"] for r in picked if r["warmup"]]
                summary.append(
                    {"tree": label, "condition": condition, "kind": kind, "n": len(times),
                     "p50": round(statistics.median(times), 3), "p95": round(p95(times), 3),
                     "first_uncounted": warm[0] if warm else None,
                     "attached": sum(1 for r in counted if r["attached"]),
                     "load1_min": min(loads), "load1_max": max(loads), "cores": cores}
                )  # fmt: skip
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print("| checkout | demo | prompts | n | p50 s | p95 s | first, uncounted s | attached | load (1 min) |")
    print("|---|---|---|---|---|---|---|---|---|")
    for s in summary:
        print(
            f"| {s['tree']} | {s['condition']} | {s['kind'].replace('_', ' ')} | {s['n']} | {s['p50']} | "
            f"{s['p95']} | {s['first_uncounted']} | {s['attached']} | {s['load1_min']} to {s['load1_max']} |"
        )
    names = sorted(outputs)
    same = all(outputs[k] == outputs[names[0]] for k in names)
    print(f"\nNaming prompts' outputs identical across {', '.join(names)}: {same}")
    print(f"Command: {shlex.join([sys.executable, *sys.argv])}")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
