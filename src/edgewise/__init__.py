"""Edgewise: least-privilege context for AI agents, on Relate."""

from ._version import __version__
from .embed import Embedder, FastEmbedder, HashEmbedder, embedder_for
from .schema import Schema, SchemaError
from .scope import CompiledScope, Limits, Scope, ScopeError, compile_scope, load_scope
from .store import Store, StoreError, StoreMeta
from .walker import (
    EdgeView,
    Edgewise,
    EdgewiseError,
    FindResult,
    NeighborsResult,
    NodeView,
    Session,
)

__all__ = [
    "CompiledScope",
    "EdgeView",
    "Edgewise",
    "EdgewiseError",
    "Embedder",
    "FastEmbedder",
    "FindResult",
    "HashEmbedder",
    "Limits",
    "NeighborsResult",
    "NodeView",
    "Schema",
    "SchemaError",
    "Scope",
    "ScopeError",
    "Session",
    "Store",
    "StoreError",
    "StoreMeta",
    "__version__",
    "compile_scope",
    "embedder_for",
    "load_scope",
]
