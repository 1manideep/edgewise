"""The side with Edgewise: its brief, found before Claude Code starts and attached to the question, as
bench arm P attached it in the recorded example runs.

Arm P (``bench/arm_attached.PreBriefedArm``, the example runs' ``pilot-dev-5-notes`` recordings) asks
Edgewise's ``brief`` for the question as a question of its own (``prebrief.brief_once``), renders it as
the ``brief`` tool renders it, and sends the model one message: the question, a blank line,
``prebrief.HEAD`` and the brief (``arm_attached.attach`` and ``prebrief.block``). The model has the
bench's prompt and no tool, so it answers in one turn. The runner does the same for every run:

  open   the run's own grant is loaded and checked against the run's Edgewise home, and the walker is
         opened on the scoped copy as ``edgewise serve`` opened it for this side before: the same store,
         grant, home and profile settings (path memory off; of the environment, only the model cache
         the server was given), following the sync. Its embedding model is a new instance for each run, read
         offline from the runner's model cache and loaded here, so its load is not on the clock either.
         Not on the clock: arm P's arm was built, its model loaded, before its clock started, as the server
         opened its walker before Claude Code's session was ready. It is counted in the side's
         ``startup_ms``.
  brief  ``brief`` for the question as a new question, rendered and attached. On the side's clock, as
         its first step (``pre``): arm P's clock covered exactly this.
  close  the walker is closed. Nothing of a run stays in the runner; the next run opens its own.

All three run on one thread (a Relate connection belongs to the thread that opened it). The items handed
over are the node ids in the brief's own receipt in the run's audit log, as they were when the brief was
a tool call; a brief that left no receipt is not handed over.

Where the runner cannot do what arm P did, it does the stricter thing: a brief that Edgewise refuses is
not attached as an error text (arm P would have attached it); the run stops before any Claude Code
session starts, so it costs nothing.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

from .. import prebrief
from ..audit import read_receipts
from ..bench.arm_attached import attach
from ..embed import HASH_PREFIX, PINNED, Embedder, FastEmbedder, embedder_for
from ..grants import Grant, Home, verify_grant
from ..render import render
from ..settings import load as load_settings
from ..settings import parse_assignments
from ..store import Store
from ..walker import Edgewise
from .catalog import Catalog, short_input, short_result
from .config import RunnerConfig

log = logging.getLogger("edgewise.runner")

TOOL: Final = "brief"
# The scoped server's own --set: path memory off, as the bench runs it (settings.bench_forced).
SETTINGS: Final = ("memory.enabled=off",)
WARM_TEXT: Final = "Which tickets block this one?"  # a fixed text; no visitor's question is ever used


class BriefError(RuntimeError):
    """The brief could not be built. The message is one plain sentence: no question, no path."""


@dataclass(frozen=True)
class Attached:
    """One run's brief, attached: what goes to stdin, what was handed over, and its two times."""

    question: str
    text: str  # the brief as the brief tool renders it
    message: str  # the question with the brief after it: the side's whole stdin
    nodes: tuple[str, ...]  # the node ids in the brief's receipt, each once
    open_ms: int  # opening the walker: startup, not on the clock
    brief_ms: int  # finding the brief and attaching it: the side's first step on the clock

    def step(self, catalog: Catalog) -> dict[str, Any]:
        """The brief as the side's first step, in the shape the example runs give it (``pre``: attached
        before Claude starts, so not a tool call of Claude's)."""
        nodes = list(self.nodes)
        return {
            "kind": "tool",
            "name": TOOL,
            "pre": True,
            "input": short_input(TOOL, {"question": self.question}),
            "result": short_result(TOOL, self.text, False, catalog),
            "items": len(nodes),
            "private": catalog.private_of(nodes),
            "ms": self.brief_ms,
        }


class Briefer(Protocol):
    def warm(self, cfg: RunnerConfig, store: Path) -> None: ...

    def __call__(
        self,
        cfg: RunnerConfig,
        store: Path,
        grant: Path,
        home: Path,
        question: str,
        clock: Callable[[], float],
    ) -> Attached: ...


def settings_env(cfg: RunnerConfig) -> dict[str, str]:
    """The one Edgewise setting the scoped server's environment held: its model cache. Nothing else of the
    runner's own environment reaches the brief's settings, as nothing else reached the server's."""
    return {"EDGEWISE_MODEL_CACHE": str(cfg.model_cache)}


def model_problem(cfg: RunnerConfig, model: str, dimensions: int) -> str | None:
    """Why the store's embedding model cannot be loaded offline from the runner's cache, or None."""
    if model.startswith(HASH_PREFIX):
        return None
    pin = PINNED.get(model)
    if pin is None:
        return f"{model} is not a pinned model"
    folder = pin.folder(cfg.model_cache)
    if not all((folder / name).is_file() for name in pin.files):
        return f"{model} is not in {cfg.model_cache}"
    return None


def embedder(cfg: RunnerConfig, model: str, dimensions: int) -> Embedder:
    """A new embedder for one run. The scoped server ran with HF_HUB_OFFLINE=1 and never downloaded; here
    a model that is not already in the cache is refused before anything could reach the network."""
    if model_problem(cfg, model, dimensions) is not None:
        raise BriefError("The embedding model is not on the server.")
    if model.startswith(HASH_PREFIX):
        return embedder_for(model, dimensions)
    return FastEmbedder(model, dimensions, cache_dir=cfg.model_cache)


def loaded(cfg: RunnerConfig, model: str, dimensions: int) -> Embedder:
    """``embedder`` with its model loaded now (a model loads on its first text, so a fixed one is given)."""
    emb = embedder(cfg, model, dimensions)
    try:
        emb.embed_query(WARM_TEXT)
    except Exception as e:
        raise BriefError("The embedding model could not be loaded.") from e
    return emb


def _ms(seconds: float) -> int:
    return max(0, round(seconds * 1000))


def receipt_nodes(audit: Path) -> tuple[str, ...]:
    """The node ids of the last brief the run's audit log holds a result for, each once."""
    found = [r for r in read_receipts(audit) if r.tool == TOOL and r.decision == "RESULT"]
    if not found:
        raise BriefError("The Edgewise brief left no receipt, so it is not handed over.")
    return tuple(dict.fromkeys(found[-1].nodes))


class EngineBriefer:
    """The brief built by this Edgewise, in the runner's own process."""

    def __init__(self) -> None:
        self._models: dict[Path, tuple[str, int]] = {}  # each store copy's embedding model, read once

    def model_of(self, store: Path) -> tuple[str, int]:
        if store not in self._models:
            with Store.open(store, read_only=True) as s:
                self._models[store] = (s.meta.embedding_model, int(s.meta.embedding_dimensions))
        return self._models[store]

    def warm(self, cfg: RunnerConfig, store: Path) -> None:
        """Before the first run: load the store's embedding model once and drop it. The model's libraries
        are imported once per process, and that import never lands on a visitor's clock; a model that
        cannot load keeps the runner from going live. Nothing is kept but the model's name."""
        model, dims = self.model_of(store)
        loaded(cfg, model, dims)

    def __call__(
        self,
        cfg: RunnerConfig,
        store: Path,
        grant: Path,
        home: Path,
        question: str,
        clock: Callable[[], float],
    ) -> Attached:
        started = clock()
        h = Home(home)
        try:
            g = Grant.load(grant)
            verify_grant(h, g)  # refuse a file that is not a grant this run's home issued
            settings = load_settings(home=home, flags=parse_assignments(SETTINGS), env=settings_env(cfg))
            model, dims = self.model_of(store)
            ew = Edgewise.open(
                store,
                grant=g,
                home=h,
                embedder=loaded(cfg, model, dims),  # loaded in startup, not on the side's clock
                settings=settings,
                follow_sync=True,
            )
        except BriefError:
            raise
        except Exception as e:
            raise BriefError("Edgewise could not open on the run's grant.") from e
        try:
            opened = clock()
            text = render(prebrief.brief_once(ew, question, client=prebrief.CLIENT))
            message = attach(question, [prebrief.block(text)])
            done = clock()
        except Exception as e:
            raise BriefError("Edgewise could not find the brief.") from e
        finally:
            ew.close()
        nodes = receipt_nodes(h.root / "audit.jsonl")
        return Attached(question, text, message, nodes, _ms(opened - started), _ms(done - opened))
