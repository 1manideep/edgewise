"""Lifecycle: outdated items, redirects, badges, tags, aliases, pins, lenses, conflicts and shortcut
patterns, as facts that are only ever added, resolved per region into one immutable ``LifeView``.

The core (this package's ``facts``, ``log``, ``resolve`` and ``view`` modules):

* ``Fact``: one statement about one item, from a note, a rule, the owner, an agent or an export.
* the lifecycle log in the home: the owner's marks, rules applies and agents' proposals, hash chained,
  with a head signed under the store's secret, each entry receipted in ``audit.jsonl``.
* ``resolve``: owner over rule over note, agents never; per region, from the region alone.
* ``LifeView``: what a region shows, and ``LifeView.EMPTY``, the sentinel that keeps every caller on
  today's code path, byte for byte, when there is no lifecycle.

Nothing outside this package imports it unless lifecycle is on: with ``lifecycle.enabled = off`` it is
never imported, and importing it has no side effect.

The library surface (spec section 6): ``mark``, ``unmark``, ``apply_rules`` (the rules package, which
records through ``record_rules``), ``resolve(store, region, home, as_of) -> LifeView`` and ``verify``.
"""

from __future__ import annotations

from .facts import (
    FIELDS,
    MULTI,
    OUTSIDE,
    RANK,
    SINGLE,
    STORE_LABEL,
    Fact,
    FactError,
    as_of_instant,
    check_fact,
    content_digest,
    fact_problem,
    facts_digest,
    folder_origin,
    normalize_at,
    normalize_value,
    shortcut_subject,
)
from .log import (
    NOT_VERIFIED,
    AppliedRules,
    LifecycleError,
    LifecycleLogError,
    LogEntry,
    LogReader,
    LogState,
    Mark,
    MarkRefused,
    Proposal,
    ProposalRefused,
    accept,
    applied_rules,
    history,
    mark,
    mark_many,
    proposals,
    propose,
    receipt_fields,
    record_rules,
    reject,
    seal,
    unmark,
    verify,
)
from .resolve import (
    DEFAULT_SETTINGS,
    Evaluate,
    FieldWinner,
    LifeSettings,
    LifeSource,
    RegionContext,
    compute,
    explain,
    export_facts,
    export_from,
    gather,
    home_has_facts,
    resolve,
    status_of,
    store_facts,
    store_has_facts,
    winner,
)
from .view import LifeView, Redirect, Shortcut, Status

__all__ = [
    "DEFAULT_SETTINGS",
    "FIELDS",
    "MULTI",
    "NOT_VERIFIED",
    "OUTSIDE",
    "RANK",
    "SINGLE",
    "STORE_LABEL",
    "AppliedRules",
    "Evaluate",
    "Fact",
    "FactError",
    "FieldWinner",
    "LifeSettings",
    "LifeSource",
    "LifeView",
    "LifecycleError",
    "LifecycleLogError",
    "LogEntry",
    "LogReader",
    "LogState",
    "Mark",
    "MarkRefused",
    "Proposal",
    "ProposalRefused",
    "Redirect",
    "RegionContext",
    "Shortcut",
    "Status",
    "accept",
    "applied_rules",
    "as_of_instant",
    "check_fact",
    "compute",
    "content_digest",
    "explain",
    "export_facts",
    "export_from",
    "fact_problem",
    "facts_digest",
    "folder_origin",
    "gather",
    "history",
    "home_has_facts",
    "mark",
    "mark_many",
    "normalize_at",
    "normalize_value",
    "proposals",
    "propose",
    "receipt_fields",
    "record_rules",
    "reject",
    "resolve",
    "seal",
    "shortcut_subject",
    "status_of",
    "store_facts",
    "store_has_facts",
    "unmark",
    "verify",
    "winner",
]
