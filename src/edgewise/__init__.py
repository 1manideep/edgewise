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
from .schema import Schema, SchemaError
from .scope import CompiledScope, Limits, Scope, ScopeError, compile_scope, load_scope
from .store import Store, StoreError, StoreMeta
from .walker import (
    Budget,
    EdgeView,
    Edgewise,
    EdgewiseDenied,
    EdgewiseError,
    FindResult,
    NeighborsResult,
    NextHopResult,
    NodeView,
    PathResult,
    PathView,
    Session,
    SessionSummary,
)

__all__ = [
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
    "NeighborsResult",
    "NextHopResult",
    "NodeView",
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
    "SessionSummary",
    "Store",
    "StoreError",
    "StoreMeta",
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
    "revoke",
    "verify",
]
