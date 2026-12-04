"""What a race needs from the rest of Edgewise: a folder to read, and a brief to build.

A backend is chosen by the server, never by the visitor: the request names a ``dataset`` (a short id)
and a ``mode``, and the backend maps them to a folder it owns. A visitor's path is never read.

``StaticBackend`` serves one folder and one brief function (tests, the video). ``EdgewiseBackend``
wires a real walker: its brief is ``prebrief.brief_once`` under the walker's grant.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, cast

FAIR = "fair"  # both sides see the same files: the mode that counts


class BackendError(ValueError):
    """A dataset or mode the backend does not serve, or a folder it cannot open."""


@dataclass(frozen=True)
class RaceSpec:
    """One race as asked for."""

    race_id: str
    question: str
    mode: str = FAIR
    dataset: str = "default"


@dataclass(frozen=True)
class BriefOutcome:
    text: str
    items: int = 0
    meta: dict[str, Any] = field(default_factory=dict)


class RaceBackend(Protocol):
    modes: Sequence[str]

    def folder_for(self, spec: RaceSpec) -> Path:
        """The notes folder the folder side reads for this race (raises ``BackendError``)."""
        ...

    async def build_brief(self, spec: RaceSpec) -> BriefOutcome:
        """The Edgewise side's brief for the question. Its time is measured by the caller."""
        ...


BriefFn = Callable[[str], BriefOutcome | Awaitable[BriefOutcome]]


class StaticBackend:
    """One folder, one brief function, any dataset id of ``datasets`` (default: just ``default``)."""

    def __init__(
        self,
        folder: Path,
        brief: BriefFn,
        *,
        modes: Sequence[str] = (FAIR,),
        datasets: Sequence[str] = ("default",),
    ) -> None:
        self.folder = Path(folder)
        self._brief_fn = brief
        self.modes = tuple(modes)
        self.datasets = tuple(datasets)

    def folder_for(self, spec: RaceSpec) -> Path:
        if spec.dataset not in self.datasets:
            raise BackendError(f"there is no dataset {spec.dataset!r}")
        return self.folder

    async def build_brief(self, spec: RaceSpec) -> BriefOutcome:
        fn = self._brief_fn
        out: BriefOutcome | Awaitable[BriefOutcome]
        if inspect.iscoroutinefunction(fn):
            out = fn(spec.question)
        else:  # a plain function runs on a worker thread, so it never holds up the other side's stream
            out = await asyncio.to_thread(cast(Callable[[str], Any], fn), spec.question)
        if isinstance(out, BriefOutcome):
            return out
        return cast(BriefOutcome, await out)


class EdgewiseBackend(StaticBackend):
    """The real thing: a walker (its grant decides what the brief may name) and ``folder``, the notes
    folder written from the same region, so both sides see the same files.

    Relate connections belong to the thread that opened them, so there are two ways to give the backend
    a walker, and the brief runs on the thread that owns it:

    - ``EdgewiseBackend(ew, folder)``: ``ew`` was opened on the server's event-loop thread, and the brief
      (milliseconds) runs there, holding the loop for that long;
    - ``EdgewiseBackend(None, folder, open_walker=fn)``: ``fn()`` opens the walker, on a worker thread of
      this backend's own, which then runs every brief. The event loop is never held. Call ``close()``.
    """

    def __init__(
        self,
        ew: Any,
        folder: Path,
        *,
        open_walker: Callable[[], Any] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(folder, self._unused, **kwargs)
        if (ew is None) == (open_walker is None):
            raise BackendError("give either a walker or a function that opens one")
        self.ew = ew
        self._open = open_walker
        self._worker = (
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="race-walker") if open_walker else None
        )
        self._one_at_a_time = asyncio.Lock()  # one walker, one question at a time

    @staticmethod
    def _unused(question: str) -> BriefOutcome:  # pragma: no cover - build_brief is overridden
        raise NotImplementedError

    def _make_brief(self, question: str) -> BriefOutcome:
        from ..prebrief import brief_once  # imported here: the walker pulls in the graph database

        if self.ew is None:
            assert self._open is not None
            self.ew = self._open()  # first call: opened on this worker thread
        result = brief_once(self.ew, question, client="race")
        return BriefOutcome(result.text, items=len(result.nodes))

    async def build_brief(self, spec: RaceSpec) -> BriefOutcome:
        async with self._one_at_a_time:
            if self._worker is None:
                return self._make_brief(spec.question)
            return await asyncio.get_running_loop().run_in_executor(
                self._worker, self._make_brief, spec.question
            )

    def close(self) -> None:
        if self._worker is not None:
            if self.ew is not None:
                self._worker.submit(self.ew.close).result(timeout=10)
            self._worker.shutdown(wait=False)
