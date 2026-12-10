"""Edgewise: least-privilege context for AI agents, on Relate.

The names below are imported when first used, not with the package: a command that needs one small module
(the prompt hook's quick check, say) does not pay for the walker, the store and numpy.
"""

from __future__ import annotations

import sys
from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING, Any

from ._version import __version__

if TYPE_CHECKING:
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


# name -> the module it comes from
_WHERE = {
    "ChainCheck": "audit",
    "Receipt": "audit",
    "read_receipts": "audit",
    "verify": "audit",
    "Embedder": "embed",
    "FastEmbedder": "embed",
    "HashEmbedder": "embed",
    "embedder_for": "embed",
    "Gate": "grants",
    "Grant": "grants",
    "GrantError": "grants",
    "Home": "grants",
    "attenuate_grant": "grants",
    "grant_for_store": "grants",
    "issue_grant": "grants",
    "load_agent": "grants",
    "new_agent": "grants",
    "revoke": "grants",
    "Region": "region",
    "RegionError": "region",
    "render": "render",
    "AnswerResult": "results",
    "AnyResult": "results",
    "Budget": "results",
    "EdgeView": "results",
    "FindResult": "results",
    "NodeView": "results",
    "Opening": "results",
    "PathResult": "results",
    "PathView": "results",
    "Spent": "results",
    "WalkResult": "results",
    "WhyResult": "results",
    "Schema": "schema",
    "SchemaError": "schema",
    "CompiledScope": "scope",
    "Limits": "scope",
    "Scope": "scope",
    "ScopeError": "scope",
    "compile_scope": "scope",
    "load_scope": "scope",
    "Store": "store",
    "StoreError": "store",
    "StoreMeta": "store",
    "Edgewise": "walker",
    "EdgewiseDenied": "walker",
    "EdgewiseError": "walker",
    "Session": "walker",
}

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


def __getattr__(name: str) -> Any:
    where = _WHERE.get(name)
    if where is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{where}", __name__), name)
    globals()[name] = value  # the next lookup is a plain attribute
    return value


class _Package(ModuleType):
    """The package, whose ``render`` stays the function: importing the submodule ``edgewise.render`` sets
    the package's attribute of that name to the module, which the eager imports used to set back."""

    def __setattr__(self, name: str, value: Any) -> None:
        if name in _WHERE and isinstance(value, ModuleType):
            return
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _Package
