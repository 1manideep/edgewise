"""The runner's command line (settings from EDGEWISE_RUNNER_*, the token from CLAUDE_CODE_OAUTH_TOKEN).

python -m edgewise.runner serve    prepare the store copies, then serve the HTTP endpoints
python -m edgewise.runner check    what is installed and ready; changes nothing, prints no secret
python -m edgewise.runner once "Which tickets is QRY-49 blocked by?"
                                   one real run from the shell, steps printed as they come (the VM-day
                                   smoke test; it counts against the subscription like any run)
python -m edgewise.runner live --store PATH --state DIR [--host 127.0.0.1] [--port 8850]
        [--public-host NAME]... [--trusted-proxies N] [--origin URL]... [--brief-per-minute 20]
        [--mcp-per-minute 60]
                                   the live service (live.py): the Ask box's comparison and the two
                                   public MCP links, no model and no sign-in token; the store is only read
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import secrets
import subprocess
import sys
from pathlib import Path
from typing import Any

from .. import ports
from .admission import Admission, DayLedger, UsageMeter
from .attach import model_problem
from .config import TOKEN_ENV, ConfigError, RunnerConfig
from .prepare import PrepareError, file_sha256, prepare
from .run import RunError, Runner

log = logging.getLogger("edgewise.runner")


def _version(argv: list[str]) -> str:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=30, check=False)  # noqa: S603
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"cannot run ({type(e).__name__})"
    return (
        (done.stdout or done.stderr).strip().splitlines()[0] if (done.stdout or done.stderr).strip() else "?"
    )


def check(cfg: RunnerConfig) -> int:
    """Print what is ready. Exit 0 when a run could start now."""
    problems: list[str] = []

    def line(label: str, value: str, ok: bool = True) -> None:
        print(f"{'ok ' if ok else 'NO '} {label}: {value}")
        if not ok:
            problems.append(label)

    line(
        "claude",
        _version([str(cfg.claude), "--version"]) if cfg.claude.is_file() else f"missing at {cfg.claude}",
        cfg.claude.is_file(),
    )
    line(
        "relate",
        _version([str(cfg.relate), "--version"]) if cfg.relate.is_file() else f"missing at {cfg.relate}",
        cfg.relate.is_file(),
    )
    line(
        "sign-in token",
        "present (not shown)" if os.environ.get(TOKEN_ENV) else f"{TOKEN_ENV} is not set",
        bool(os.environ.get(TOKEN_ENV)),
    )
    line(
        "api key",
        "not set"
        if not os.environ.get("ANTHROPIC_API_KEY")
        else "ANTHROPIC_API_KEY is set; it is never passed on",
        True,
    )
    line("crew scope", str(cfg.scope_path), cfg.scope_path.is_file())
    store_ok = cfg.store.exists()
    line("demo store", str(cfg.store.resolve()) if store_ok else f"missing at {cfg.store}", store_ok)
    if store_ok:
        model = _store_model(cfg)
        if model is None:
            line("embedding model", "the demo store cannot be read", False)
        else:
            problem = model_problem(cfg, *model)
            line("embedding model", problem or f"{model[0]} in {cfg.model_cache}", problem is None)
        digest = file_sha256(cfg.store.resolve())
        marker = cfg.stores_dir / digest[:16] / "ready.json"
        if marker.is_file():
            b = json.loads(marker.read_text(encoding="utf-8")).get("boundary", {})
            region, inside = b.get("region"), b.get("private_inside")
            line("store copies", f"ready, crew region {region} with {inside} private items inside")
        else:
            line("store copies", "not made yet (the service makes them when it starts)", False)
    print(
        f"    model {cfg.model}, timeout {cfg.timeout_seconds:g} s, {cfg.max_concurrent} at once, "
        f"{cfg.per_visitor_per_day} per visitor and {cfg.daily_runs} in all per day, "
        f"usage stop {cfg.usage_stop:.0%}"
    )
    print(f"    origins: {', '.join(cfg.allowed_origins)}")
    return 1 if problems else 0


def _store_model(cfg: RunnerConfig) -> tuple[str, int] | None:
    """The demo store's embedding model, which the side with Edgewise's brief loads offline."""
    from ..store import Store

    try:
        with Store.open(cfg.store.resolve(), read_only=True) as s:
            return s.meta.embedding_model, int(s.meta.embedding_dimensions)
    except Exception:  # a check reports; it never stops on what it found
        return None


def build(cfg: RunnerConfig) -> tuple[Runner, Admission]:
    usage = UsageMeter(cfg.usage_path, cfg.usage_stop)
    runner = Runner(cfg, token=os.environ.get(TOKEN_ENV) or None, prepared=None, usage=usage)
    admission = Admission(cfg, DayLedger(cfg.ledger_path), usage)
    return runner, admission


def ready(runner: Runner, *, clear: bool = True) -> None:
    """Make the store copies, then load the brief's embedding model once. ``clear``: also remove run
    folders a crash left behind, which only the service may do when it starts; a shell run beside a
    serving service must leave its runs alone."""
    if clear:
        runner.clear_leftovers()
    runner.not_live_reason = "The demo store is being prepared."
    try:
        prepared = prepare(runner.cfg)
    except (PrepareError, OSError) as e:
        runner.not_live_reason = "The demo store could not be prepared."
        log.error("not live: %s", e)
        return
    runner.prepared = prepared
    try:
        runner.warm()
    except Exception as e:  # any reason at all: a brief that cannot be built must not go live
        runner.prepared = None
        runner.not_live_reason = "The Edgewise brief cannot be built on the server."
        log.error("not live: the brief's embedding model did not load: %s", e)
        return
    runner.not_live_reason = None
    log.info("live on store %s (%s)", runner.prepared.source.name, runner.prepared.digest[:12])


def serve(cfg: RunnerConfig) -> int:
    from .app import Service, create_app

    # The port is held from here, before the store copies are made.
    sock = ports.hold_port(cfg.host, cfg.port, "EDGEWISE_RUNNER_PORT={port} python -m edgewise.runner serve")
    runner, admission = build(cfg)
    app = create_app(Service(cfg, runner, admission), on_startup=lambda: ready(runner))
    ports.serve_on(
        app, sock, host=cfg.host, port=cfg.port, log_level="info", access_log=False, proxy_headers=False
    )
    return 0


def once(cfg: RunnerConfig, question: str) -> int:
    runner, _admission = build(cfg)
    ready(runner, clear=False)

    async def show(name: str, data: dict[str, Any]) -> None:
        if name == "step":
            s = data["step"]
            what = (
                f"turn {s['turn']}: {s['tokens_in']} in, {s['tokens_out']} out"
                if s["kind"] == "model"
                else (
                    f"{s['name']}{' (attached before Claude started)' if s['pre'] else ''}: "
                    f"{s['items']} items, {len(s['private'])} private"
                )
            )
            print(f"  {data['side']:<6} {s['ms']:>6} ms  {what}", flush=True)
        elif name == "side_start":
            print(f"  {data['side']:<6} ready after {data['startup_ms']} ms ({data['model']})", flush=True)

    try:
        result = asyncio.run(runner.compare(secrets.token_urlsafe(9), question, show))
    except RunError as e:
        print(f"refused: {e.code} ({e.status}): {e.message}", file=sys.stderr)
        return 1
    for side in ("open", "scoped"):
        t = result["sides"][side]["totals"]
        print(
            f"{side}: {t['tokens_in']} tokens in, {t['tool_calls']} tool calls, {t['ms']} ms, "
            f"{t['private']} private {t['private_ids']}\n  {result['sides'][side]['answer']}"
        )
    return 0


def live_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m edgewise.runner live", description="The live service.")
    p.add_argument("--store", type=Path, required=True, help="world v2's store, opened read-only")
    p.add_argument("--state", type=Path, required=True, help="the service's folder: receipts, key, home")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8850)
    p.add_argument("--public-host", action="append", default=[], help="a name the service answers to")
    p.add_argument("--trusted-proxies", type=int, default=0, help="proxies in front that set X-Forwarded-For")
    p.add_argument("--origin", action="append", default=[], help="another page origin to answer")
    p.add_argument("--brief-per-minute", type=int, default=20)
    p.add_argument("--mcp-per-minute", type=int, default=60)
    return p


def live(argv: list[str]) -> int:
    """Serve the live service. Health answers at once; the store opens and warms on a thread."""
    from .live import create_app

    opts = live_parser().parse_args(argv)
    if not opts.store.is_file():
        print(f"there is no store at {opts.store}", file=sys.stderr)
        return 2
    if opts.trusted_proxies < 0 or opts.brief_per_minute < 1 or opts.mcp_per_minute < 1:
        print("--trusted-proxies must be 0 or more, and the limits 1 or more", file=sys.stderr)
        return 2
    sock = ports.hold_port(opts.host, opts.port, "python -m edgewise.runner live --port {port}")
    state = opts.state.resolve()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(state, 0o700)
    (state / "home").mkdir(mode=0o700, exist_ok=True)
    app = create_app(
        opts.store.resolve(),
        state,
        public_hosts=opts.public_host,
        trusted_proxies=opts.trusted_proxies,
        origins=opts.origin,
        brief_per_minute=opts.brief_per_minute,
        mcp_per_minute=opts.mcp_per_minute,
    )
    ports.serve_on(
        app,
        sock,
        host=opts.host,
        port=opts.port,
        log_level="info",
        access_log=False,
        server_header=False,
        proxy_headers=False,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    if args[:1] == ["live"]:
        return live(args[1:])
    try:
        cfg = RunnerConfig.from_env(os.environ)
    except ConfigError as e:
        print(f"bad setting: {e}", file=sys.stderr)
        return 2
    if args[:1] == ["serve"] and len(args) == 1:
        return serve(cfg)
    if args[:1] == ["check"] and len(args) == 1:
        return check(cfg)
    if args[:1] == ["once"] and len(args) == 2:
        return once(cfg, args[1])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
