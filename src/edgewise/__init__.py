"""Edgewise: least-privilege context for AI agents, on Relate."""

from ._version import __version__
from .audit import ChainCheck, Receipt, read_receipts, verify
from .embed import Embedder, FastEmbedder, HashEmbedder, embedder_for
from .grants import (
    Gate,
    Grant,
    GrantError,
    Home,
    attenuate_grant,
    grant_for_store,
    issue_grant,
    load_agent,
    new_agent,
    revoke,
)
from .region import Region, RegionError
from .render import render
from .results import (
    AnswerResult,
    AnyResult,
    Budget,
    EdgeView,
    FindResult,
    NodeView,
    Opening,
    PathResult,
    PathView,
    Spent,
    WalkResult,
    WhyResult,
)
from .schema import Schema, SchemaError
from .scope import CompiledScope, Limits, Scope, ScopeError, compile_scope, load_scope
from .store import Store, StoreError, StoreMeta
from .walker import Edgewise, EdgewiseDenied, EdgewiseError, Session

__all__ = [
    "AnswerResult",
    "AnyResult",
    "Budget",
    "ChainCheck",
    "CompiledScope",
    "EdgeView",
    "Edgewise",
    "EdgewiseDenied",
    "EdgewiseError",
    "Embedder",
    "FastEmbedder",
    "FindResult",
    "Gate",
    "Grant",
    "GrantError",
    "HashEmbedder",
    "Home",
    "Limits",
    "NodeView",
    "Opening",
    "PathResult",
    "PathView",
    "Receipt",
    "Region",
    "RegionError",
    "Schema",
    "SchemaError",
    "Scope",
    "ScopeError",
    "Session",
    "Spent",
    "Store",
    "StoreError",
    "StoreMeta",
    "WalkResult",
    "WhyResult",
    "__version__",
    "attenuate_grant",
    "compile_scope",
    "embedder_for",
    "grant_for_store",
    "issue_grant",
    "load_agent",
    "load_scope",
    "new_agent",
    "read_receipts",
    "render",
    "revoke",
    "verify",
]
