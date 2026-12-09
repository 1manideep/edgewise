"""Both sides of one question: start them, read them, time them, stop them, clean up after them.

Each side is a ``claude -p`` process in its own session and process group (``start_new_session``), so
stopping a side stops its MCP server too: the whole group gets SIGTERM, then SIGKILL two seconds later.
A side is stopped as soon as it fails (its server did not start, a usage limit, more turns than the cap),
and both are stopped when the question's hard timeout passes or the visitor goes away. Whatever happens,
both run folders are deleted before ``compare`` returns.

Events go out through ``emit(name, data)`` while they happen:

  side_start  {side, startup_ms, model}       the side's session is up (its server connected)
  step        {side, index, step}             one finished step, in the page's step shape (side_done
                                              has the final numbers: the last step's ms also counts the
                                              moment until the result event)
  side_done   {side, data}                    the whole side: steps, totals, answer

``compare`` returns the ``edgewise-compare/1`` object, or raises ``RunError``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import signal
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from ..audit import Receipt, read_receipts
from . import FORMAT
from .admission import UsageMeter
from .config import RunnerConfig
from .convert import SideFailure, SideStream
from .launch import SIDES, Launch, RunDirs, Side, prepare_launch
from .prepare import Prepared, issue_grant

log = logging.getLogger("edgewise.runner")

Emit = Callable[[str, dict[str, Any]], Awaitable[None]]
GrantIssuer = Callable[[RunnerConfig, Path, Path], Path]

LINE_LIMIT: Final = 16 * 1024 * 1024  # one stream-json line; a tool result is one line
STOP_GRACE: Final = 2.0
STDERR_KEPT: Final = 4096
# HTTP status per failure code. The page plays the example run for every one of them.
STATUS: Final = {
    "not_live": 503,
    "not_signed_in": 503,
    "tools_down": 503,
    "usage_limit": 503,
    "timeout": 504,
    "step_cap": 502,
    "run_failed": 502,
}
# When the two sides fail differently, the one the owner can act on is reported.
PRIORITY: Final = ("usage_limit", "not_signed_in", "tools_down", "step_cap", "timeout", "run_failed")


class RunError(Exception):
    """A run that did not finish. ``spent`` is False only when no Claude Code process was started, so
    the run is not counted against the day."""

    def __init__(
        self, code: str, message: str, retry_after: int | None = None, *, spent: bool = True
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = STATUS.get(code, 502)
        self.retry_after = retry_after
        self.spent = spent


def _kill_group(pid: int, sig: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, sig)


class Runner:
    def __init__(
        self,
        cfg: RunnerConfig,
        *,
        token: str | None,
        prepared: Prepared | None,
        usage: UsageMeter | None = None,
        grant_issuer: GrantIssuer = issue_grant,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cfg = cfg
        self.token = token
        self.prepared = prepared
        self.usage = usage
        self.grant_issuer = grant_issuer
        self.clock = clock
        self.not_live_reason: str | None = None

    @property
    def live(self) -> bool:
        return self.why_not_live() is None

    def why_not_live(self) -> str | None:
        if not self.token:
            return "Claude Code is not signed in on the server."
        if self.prepared is None:
            return self.not_live_reason or "The demo store is not ready yet."
        if not self.cfg.claude.is_file() or not self.cfg.relate.is_file():
            return "Claude Code or Relate is not installed on the server."
        return None

    def clear_leftovers(self) -> None:
        """Run folders a crash left behind (a run folder never outlives its run otherwise)."""
        if self.cfg.runs_dir.is_dir():
            for d in self.cfg.runs_dir.iterdir():
                RunDirs(d).remove()

    # One question -----------------------------------------------------------------------------------

    async def compare(self, run_id: str, question: str, emit: Emit) -> dict[str, Any]:
        why = self.why_not_live()
        if why is not None or self.prepared is None or not self.token:
            raise RunError("not_live", why or "Live runs are off.", spent=False)
        prepared, token = self.prepared, self.token
        started = datetime.now(UTC)
        dirs: dict[Side, RunDirs] = {}
        try:
            for side in SIDES:
                dirs[side] = RunDirs.create(self.cfg.runs_dir, run_id, side)
            try:
                grant = await asyncio.to_thread(
                    self.grant_issuer, self.cfg, prepared.scoped_store, dirs["scoped"].edgewise_home
                )
            except Exception as e:
                log.error("run %s: the crew grant could not be issued: %s", run_id, type(e).__name__)
                raise RunError("not_live", "The Edgewise grant could not be issued.", spent=False) from e
            launches: dict[Side, Launch] = {
                "open": prepare_launch(
                    self.cfg, "open", dirs["open"], token, store=prepared.open_store, grant=None
                ),
                "scoped": prepare_launch(
                    self.cfg, "scoped", dirs["scoped"], token, store=prepared.scoped_store, grant=grant
                ),
            }
            audit = dirs["scoped"].edgewise_home / "audit.jsonl"
            streams = {
                side: SideStream(
                    side,
                    prepared.catalog,
                    spawned_at=0.0,
                    receipts=self._receipt_reader(audit) if side == "scoped" else None,
                    max_turns=self.cfg.max_turns,
                )
                for side in SIDES
            }
            sides: dict[str, dict[str, Any]] = {}
            try:
                async with asyncio.timeout(self.cfg.timeout_seconds):
                    await self._both(launches, question, streams, emit, sides)
            except TimeoutError:
                raise RunError(
                    "timeout", f"The run took longer than {self.cfg.timeout_seconds:g} seconds."
                ) from None
            failures = [f for f in (streams[s].failure for s in SIDES) if f is not None]
            if failures:
                worst = min(
                    failures, key=lambda f: PRIORITY.index(f.code) if f.code in PRIORITY else len(PRIORITY)
                )
                retry = (
                    self.usage.blocked_for()
                    if self.usage is not None and worst.code == "usage_limit"
                    else None
                )
                raise RunError(worst.code, worst.message, retry or None)
            result = {
                "format": FORMAT,
                "label": "Live run",
                "live": True,
                "run_id": run_id,
                "started_at": started.isoformat(timespec="seconds"),
                "question": question,
                "model": sides["open"]["model"] or self.cfg.model,
                "sides": sides,
            }
            o, s = sides["open"]["totals"], sides["scoped"]["totals"]
            log.info(
                "run %s ok: open %d ms %d in %d calls %d private; scoped %d ms %d in %d calls %d private",
                run_id,
                o["ms"],
                o["tokens_in"],
                o["tool_calls"],
                o["private"],
                s["ms"],
                s["tokens_in"],
                s["tool_calls"],
                s["private"],
            )
            return result
        except RunError as e:
            log.warning("run %s refused or failed: %s", run_id, e.code)
            raise
        finally:
            for d in dirs.values():
                d.remove()

    async def _both(
        self,
        launches: dict[Side, Launch],
        question: str,
        streams: dict[Side, SideStream],
        emit: Emit,
        sides: dict[str, dict[str, Any]],
    ) -> None:
        """Both sides, at once or one after the other. A side that fails stops the other at once: the
        comparison is void, and the other side would only spend the subscription for nothing."""
        if not self.cfg.parallel:
            for s in SIDES:
                sides[s] = await self._side(launches[s], question, streams[s], emit)
                if streams[s].failure is not None:
                    return
            return
        tasks = {asyncio.create_task(self._side(launches[s], question, streams[s], emit)): s for s in SIDES}
        try:
            pending = set(tasks)
            while pending:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    side = tasks[task]
                    sides[side] = task.result()
                    if streams[side].failure is not None:
                        return
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    @staticmethod
    def _receipt_reader(audit: Path) -> Callable[[], list[Receipt]]:
        seen = 0

        def new() -> list[Receipt]:
            nonlocal seen
            try:
                fresh = read_receipts(audit, after=seen)
            except (OSError, ValueError, KeyError):
                return []
            if fresh:
                seen = fresh[-1].line
            return fresh

        return new

    async def _side(self, launch: Launch, question: str, stream: SideStream, emit: Emit) -> dict[str, Any]:
        stream.spawned_at = self.clock()
        try:
            proc = await asyncio.create_subprocess_exec(
                *launch.argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=launch.cwd,
                env=launch.env,
                start_new_session=True,
                limit=LINE_LIMIT,
            )
        except OSError as e:
            stream.failure = SideFailure(
                "not_live", f"Claude Code could not be started ({type(e).__name__})."
            )
            return stream.finish(self.clock())
        tail = bytearray()

        async def read_stderr() -> None:
            assert proc.stderr is not None
            while chunk := await proc.stderr.read(4096):
                tail.extend(chunk)
                del tail[:-STDERR_KEPT]

        errors = asyncio.create_task(read_stderr())
        index = 0
        try:
            assert proc.stdin is not None
            assert proc.stdout is not None
            proc.stdin.write(question.encode("utf-8"))
            await proc.stdin.drain()
            proc.stdin.close()
            while True:
                try:
                    line = await proc.stdout.readline()
                except (ValueError, asyncio.LimitOverrunError):
                    stream.failure = SideFailure("run_failed", "Claude Code wrote a line too long to read.")
                    break
                if not line:
                    break
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                was_ready = stream.ready
                steps = stream.feed(event, self.clock())
                if event.get("type") == "rate_limit_event" and self.usage is not None:
                    info = event.get("rate_limit_info")
                    if isinstance(info, dict):
                        self.usage.note(info)
                if stream.ready and not was_ready:
                    await emit(
                        "side_start",
                        {"side": stream.side, "startup_ms": stream.startup_ms, "model": stream.model},
                    )
                for step in steps:  # a copy: the last step's time grows to the result event at the end
                    await emit("step", {"side": stream.side, "index": index, "step": dict(step)})
                    index += 1
                if stream.failure is not None or event.get("type") == "result":
                    break
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(proc.wait(), STOP_GRACE)
        finally:
            await self._stop(proc)
            errors.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await errors
        if stream.result is None and stream.failure is None:
            said = bytes(tail).decode("utf-8", "replace").lower()
            if any(w in said for w in ("login", "oauth", "unauthorized", "authentication", "api key")):
                stream.failure = SideFailure("not_signed_in", "Claude Code on the server is not signed in.")
            else:
                stream.failure = SideFailure(
                    "run_failed", f"Claude Code stopped without a result (exit {proc.returncode})."
                )
        side = stream.finish(self.clock())
        await emit("side_done", {"side": stream.side, "data": side})
        return side

    @staticmethod
    async def _stop(proc: asyncio.subprocess.Process) -> None:
        """Stop the side's whole process group, its MCP server included, even if Claude Code has exited."""
        _kill_group(proc.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(asyncio.shield(proc.wait()), STOP_GRACE)
        except TimeoutError:
            _kill_group(proc.pid, signal.SIGKILL)
            await proc.wait()
        else:
            _kill_group(proc.pid, signal.SIGKILL)  # an MCP server that outlived Claude Code
