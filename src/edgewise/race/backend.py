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
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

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
        self._brief = brief
        self.modes = tuple(modes)
        self.datasets = tuple(datasets)

    def folder_for(self, spec: RaceSpec) -> Path:
        if spec.dataset not in self.datasets:
            raise BackendError(f"there is no dataset {spec.dataset!r}")
        return self.folder

    async def build_brief(self, spec: RaceSpec) -> BriefOutcome:
        if inspect.iscoroutinefunction(self._brief):
            out = self._brief(spec.question)
        else:  # a plain function runs on a worker thread, so it never holds up the other side's stream
            out = await asyncio.to_thread(self._brief, spec.question)
        if isinstance(out, BriefOutcome):
            return out
        return await out


class EdgewiseBackend(StaticBackend):
    """The real thing: ``ew`` is an ``Edgewise`` walker (its grant decides what the brief may name), and
    ``folder`` is the notes folder written from the same region, so both sides see the same files."""

    def __init__(self, ew: Any, folder: Path, **kwargs: Any) -> None:
        super().__init__(folder, self._unused, **kwargs)
        self.ew = ew
        self._one_at_a_time = asyncio.Lock()  # one walker, one question at a time

    @staticmethod
    def _unused(question: str) -> BriefOutcome:  # pragma: no cover - build_brief is overridden
        raise NotImplementedError

    async def build_brief(self, spec: RaceSpec) -> BriefOutcome:
        from ..prebrief import brief_once  # imported here: the walker pulls in the graph database

        async with self._one_at_a_time:
            result = await asyncio.to_thread(brief_once, self.ew, spec.question, client="race")
        return BriefOutcome(result.text, items=len(result.nodes))
