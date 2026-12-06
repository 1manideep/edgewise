"""Rules that change what agents see: ``sees`` lines become scope files, ``private`` lines become fences,
and a rules text is previewed, applied, undone and adopted (spec 3.6 and section 4).

Three things, each a plain function:

* **Compile.** ``compile_scopes(files, schema)`` turns every agent's ``sees`` and ``limits`` lines into an
  ordinary scope file plus ``[region.select]`` (``<home>/scopes/rules/<agent>.toml``). It reads no store:
  the same text always compiles to the same bytes. ``select_members`` is the owner-level rule the region
  code runs for ``[region.select]``: the items of the allowed labels that match ``any`` and not ``except``,
  minus every fence the scope does not name in ``private``.
* **Fence.** ``owner_pass(store, files, ...)`` runs the whole text once over the owner's view, in run order,
  so a ``tag`` selector in a ``private`` or ``sees`` line reads the tag lines above it (3.5). It gives the
  fence rows (``Fence.row()``, the shape ``Store.add_fences`` takes) and the rule facts at owner level.
* **Change.** ``preview`` evaluates a candidate text against the rules in force and writes nothing: per
  region, items newly outdated and back to live; per agent, items gained and lost; the lines that widen;
  the lines that do nothing in a region and why. ``apply`` refuses a widening text unless ``widen=True``
  (the refusal carries the preview), then writes fences, scope files and one owner ``RULES`` entry with its
  receipt through the lifecycle log. ``undo`` applies the text in force before the last apply, under the
  same widening check. ``adopt`` copies a folder file's held lines into the home file, which widens by
  definition, so it is applied with ``widen=True`` after the owner reads the preview.

Selectors are matched by ``edgewise.lifecycle.select`` (per region for lifecycle lines, owner-level for
access lines), so the hidden-data guarantees of that module hold here unchanged.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from .. import durable
from ..idlist import run_chunked
from . import facts as F
from . import log as L
from . import rules as R
from . import select as S

if TYPE_CHECKING:
    from ..grants import Home
    from ..schema import Schema
    from ..scope import CompiledScope
    from ..store import Store
    from .resolve import RegionContext

SCOPES_DIR: Final = ("scopes", "rules")
LIMIT_KEYS: Final[Mapping[str, str]] = {
    "hops": "max_hops_per_session",
    "items": "max_items_per_session",
    "chars": "max_chars_per_session",
    "per-call": "max_items_per_call",
}
DEFAULT_LIMITS: Final[Mapping[str, int]] = {
    "max_hops_per_session": 8,
    "max_items_per_session": 25,
    "max_chars_per_session": 12000,
    "max_items_per_call": 10,
}
SELECT_KEYS: Final = ("any", "except", "private")
HOME: Final = F.HOME_RULES


class SelectError(ValueError):
    """A ``[region.select]`` table that is not well formed. The message names the entry."""


class Widens(Exception):
    """``apply`` was asked to widen without ``widen=True``. ``preview`` holds the per-region diff the owner
    reads before he confirms."""

    def __init__(self, preview: Preview) -> None:
        self.preview = preview
        lines = "; ".join(w.message for w in preview.widening[:5])
        super().__init__(
            f"This rules text widens what agents see ({lines}). Read the preview, then apply with widen."
        )


def now() -> str:
    return F.normalize_at(datetime.now(UTC).isoformat())


# Bodies: one ``sees`` body as text ------------------------------------------------------------------------


def body_text(expr: R.SelExpr, except_: R.SelExpr | None) -> str:
    """A ``sees`` body in canonical form: ``EXPR`` or ``EXPR except EXPR``."""
    return R.print_expr(expr) + (f" except {R.print_expr(except_)}" if except_ is not None else "")


def parse_body(body: str) -> tuple[R.SelExpr, R.SelExpr | None]:
    """The selector expressions of one ``[region.select]`` entry. Refuses anything that is not exactly one
    ``sees`` body: no line breaks, no comment, no ``private`` prefix smuggled in."""
    if not isinstance(body, str) or "\n" in body or "\r" in body:
        raise SelectError(f"{body!r} is not one selector line")
    try:
        program = R.parse(f"agent x sees {body}")
    except R.RulesError as e:
        raise SelectError(f"{body!r} is not a selector: {e}") from e
    stmts = [(st, c) for _, st, c in program.numbered()]
    if len(stmts) != 1 or not isinstance(stmts[0][0], R.AgentSees) or stmts[0][0].private or stmts[0][1]:
        raise SelectError(f"{body!r} is not one selector expression")
    st = stmts[0][0]
    return st.expr, st.except_


def parse_selector(text: str) -> R.Selector:
    """One selector, as a ``private`` line or a ``[region.select] private`` entry holds it."""
    if not isinstance(text, str) or "\n" in text or "\r" in text:
        raise SelectError(f"{text!r} is not one selector")
    try:
        program = R.parse(f"private {text}")
    except R.RulesError as e:
        raise SelectError(f"{text!r} is not a selector: {e}") from e
    stmts = [(st, c) for _, st, c in program.numbered()]
    if len(stmts) != 1 or not isinstance(stmts[0][0], R.Private) or stmts[0][1]:
        raise SelectError(f"{text!r} is not one selector")
    return stmts[0][0].selector


@dataclass(frozen=True)
class SelectSpec:
    """A scope's ``[region.select]``: ``any`` (each a ``sees`` body, which may carry its own ``except``),
    ``except`` (bodies subtracted from the union) and ``private`` (the fence selectors this region is let
    through, from ``agent A sees private S`` lines). Entries are canonical text."""

    any: tuple[str, ...]
    except_: tuple[str, ...] = ()
    private: tuple[str, ...] = ()

    @classmethod
    def from_toml(cls, raw: Any) -> SelectSpec:
        """Read and check a ``[region.select]`` table. Each entry must parse and print back to itself,
        so one meaning has one spelling and one rule digest."""
        if not isinstance(raw, Mapping):
            raise SelectError("[region.select] is a table")
        extra = sorted(set(raw) - set(SELECT_KEYS))
        if extra:
            raise SelectError(f"[region.select] has no key {extra[0]!r} (any, except, private)")
        lists: dict[str, tuple[str, ...]] = {}
        for key in SELECT_KEYS:
            value = raw.get(key, [])
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise SelectError(f"[region.select] {key} is a list of selector lines")
            lists[key] = tuple(value)
        if not lists["any"]:
            raise SelectError("[region.select] any names at least one selector line")
        for key in ("any", "except"):
            for body in lists[key]:
                if body_text(*parse_body(body)) != body:
                    raise SelectError(f"[region.select] {key} entry {body!r} is not in canonical form")
        for text in lists["private"]:
            # The expression of a ``sees private`` line; it lifts the fence whose selector prints the same.
            expr, exc = parse_body(text)
            if exc is not None or R.print_expr(expr) != text:
                raise SelectError(f"[region.select] private entry {text!r} is not one canonical expression")
        return cls(lists["any"], lists["except"], lists["private"])

    def rule(self) -> dict[str, list[str]]:
        """What the canonical rule JSON carries for it (only present when the scope has the key)."""
        return {"any": list(self.any), "except": list(self.except_), "private": list(self.private)}


# Compile ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Grant:
    """One ``agent A sees ...`` line that takes effect."""

    agent: str
    file: str
    number: int
    private: bool
    expr: R.SelExpr
    except_: R.SelExpr | None

    @property
    def body(self) -> str:
        return body_text(self.expr, self.except_)


@dataclass(frozen=True)
class CompiledRules:
    """One agent's compiled scope: the scope file's fields and its text."""

    agent: str
    lines: tuple[int, ...]
    labels: tuple[str, ...]
    relationships: Mapping[str, str]
    limits: Mapping[str, int]
    select: SelectSpec

    @property
    def text(self) -> str:
        """The scope file, byte for byte (the same text always compiles to the same bytes)."""
        lo, hi = min(self.lines), max(self.lines)
        where = f"line {lo}" if lo == hi else f"lines {lo} to {hi}"
        out = [
            f"id = {_q(self.agent)}",
            f"description = {_q(f'Compiled from rules {where}. Do not edit; edit the rules file.')}",
            f"labels = [{', '.join(_q(x) for x in self.labels)}]",
            "",
            "[relationships]",
            *(f"{t} = {_q(d)}" for t, d in self.relationships.items()),
            "",
            "[limits]",
            *(f"{k} = {v}" for k, v in self.limits.items()),
            "",
            "[region.select]",
            f"any = [{', '.join(_lit(x) for x in self.select.any)}]",
        ]
        if self.select.except_:
            out.append(f"except = [{', '.join(_lit(x) for x in self.select.except_)}]")
        if self.select.private:
            out.append(f"private = [{', '.join(_lit(x) for x in self.select.private)}]")
        return "\n".join(out) + "\n"


def _q(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def _lit(text: str) -> str:
    """A TOML string for a selector line: a literal string when it can be one (selector text is full of
    double quotes), else a basic string."""
    if "'" not in text and all(ch >= " " or ch == "\t" for ch in text):
        return f"'{text}'"
    return _q(text)


def grants(files: Mapping[str, str]) -> Iterator[Grant]:
    """Every ``sees`` line that takes effect, in run order (folder-file ``sees`` lines wait for adopt)."""
    for run in R.run_order(files):
        st = run.statement
        if isinstance(st, R.AgentSees) and R.takes_effect(run):
            yield Grant(st.agent, run.file, run.number, st.private, st.expr, st.except_)


def _labels_of(sel: R.Selector, schema: Schema) -> frozenset[str] | None:
    """The labels a positive selector confines a line to, or None when it does not confine it."""
    match sel:
        case R.SelLabel(label=label):
            return frozenset({label}) & frozenset(schema.labels)
        case R.SelId(id=item) if item.label is not None:
            return frozenset({item.label}) & frozenset(schema.labels)
        case R.SelFolder():
            return frozenset(lb for lb, spec in schema.labels.items() if spec.key == S.PATH_KEY)
        case R.SelProject():
            rel = schema.relationships.get(S.IN_PROJECT)
            return frozenset(rel.from_) if rel is not None else frozenset()
    return None


def _grant_labels(g: Grant, schema: Schema) -> frozenset[str]:
    out = frozenset(schema.labels)
    for sel in g.expr.positives:
        confined = _labels_of(sel, schema)
        if confined is not None:
            out &= confined
    return out


def compile_scopes(files: Mapping[str, str], schema: Schema) -> dict[str, CompiledRules]:
    """Every agent's compiled scope, by agent name, from the rules text ``files`` (as ``AppliedRules.files``).

    * ``labels``: the labels the agent's lines can match (a line's ``label``, ``id``, ``folder`` or
      ``project`` term confines it; a line with none of them allows every label), in schema order.
    * ``relationships``: every schema link type between two allowed labels, both ways.
    * ``limits``: the v2 limits, then each ``limits`` line in file order (a later line wins per name).
    * ``[region.select]``: one ``any`` entry per line, each its own ``except``; an ``except`` every line
      shares is written once under ``except``, as the spec's example has it. ``private`` names the fence
      selectors of ``sees private`` lines."""
    by_agent: dict[str, list[Grant]] = defaultdict(list)
    for g in grants(files):
        by_agent[g.agent].append(g)
    limits: dict[str, dict[str, int]] = defaultdict(lambda: dict(DEFAULT_LIMITS))
    limit_lines: dict[str, list[int]] = defaultdict(list)
    for run in R.run_order(files):
        st = run.statement
        if isinstance(st, R.AgentLimits) and R.takes_effect(run):
            for lim in st.limits:
                limits[st.agent][LIMIT_KEYS[lim.name]] = lim.value
            limit_lines[st.agent].append(run.number)
    order = list(schema.labels)
    out: dict[str, CompiledRules] = {}
    for agent in sorted(by_agent):
        gs = by_agent[agent]
        allowed: set[str] = set()
        for g in gs:
            allowed |= _grant_labels(g, schema)
        if not allowed:
            # Every line confines itself to no label (``label Ticket and label Doc``): it matches nothing,
            # and the scope still needs a label to be a scope. Its first term's labels serve; no member
            # can come of them, since ``[region.select]`` still matches nothing.
            for g in gs:
                allowed |= _labels_of(g.expr.first, schema) or frozenset(schema.labels)
        labels = tuple(lb for lb in order if lb in allowed)
        rels = {
            t: "both"
            for t, spec in schema.relationships.items()
            if set(spec.from_) & allowed and set(spec.to) & allowed
        }
        excepts = {g.except_ for g in gs}
        shared = excepts.pop() if len(excepts) == 1 and len(gs) > 1 else None
        if shared is not None:
            any_ = _unique(R.print_expr(g.expr) for g in gs)
            exc: tuple[str, ...] = (R.print_expr(shared),)
        else:
            any_ = _unique(g.body for g in gs)
            exc = ()
        private = _unique(R.print_expr(g.expr) for g in gs if g.private)
        out[agent] = CompiledRules(
            agent=agent,
            lines=tuple(sorted({g.number for g in gs} | set(limit_lines.get(agent, ())))),
            labels=labels,
            relationships=rels,
            limits=dict(limits[agent]),
            select=SelectSpec(any_, exc, private),
        )
    return out


def _unique(xs: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(xs))


def scope_path(home: Home, agent: str) -> Path:
    """Where an agent's compiled scope lives: ``<home>/scopes/rules/<agent>.toml``."""
    if not agent or "/" in agent or agent.startswith(".") or not agent.isprintable():
        raise SelectError(f"{agent!r} is not an agent name")
    return home.root.joinpath(*SCOPES_DIR, f"{agent}.toml")


def load_compiled(text: str) -> tuple[dict[str, Any], SelectSpec | None]:
    """A compiled scope file as two parts: the ordinary scope table (what ``Scope`` reads today) and its
    ``[region.select]``, checked. Lane C's loader calls this before ``Scope.model_validate``."""
    raw = tomllib.loads(text)
    region = raw.get("region")
    if not isinstance(region, dict) or "select" not in region:
        return raw, None
    spec = SelectSpec.from_toml(region["select"])
    rest = {k: v for k, v in region.items() if k != "select"}
    plain = {k: v for k, v in raw.items() if k != "region"}
    if rest:
        plain["region"] = rest
    return plain, spec


# Owner-level selection: sees and private ------------------------------------------------------------


Facts = Mapping[str, Sequence[F.Fact]]


@dataclass(frozen=True)
class Fence:
    """One ``private`` selector's fence: items every region walls out (never a member, never a step)
    unless its scope's ``[region.select] private`` names the selector."""

    selector: str
    origin: str
    lines: tuple[int, ...]
    items: frozenset[str]

    @property
    def id(self) -> str:
        return "fence-" + hashlib.sha256(self.selector.encode("utf-8")).hexdigest()[:16]

    def row(self) -> dict[str, Any]:
        """The row ``Store.add_fences`` takes."""
        return {"id": self.id, "selector": self.selector, "origin": self.origin, "items": sorted(self.items)}


@dataclass(frozen=True)
class OwnerPass:
    """The rules text run once over the owner's view, in run order. ``sees`` is each agent's grants with
    the items each matched, ``fences`` the fences by selector text, ``facts`` the rule facts at owner
    level, and ``matched`` per run ``seq`` how many items the line touched."""

    sees: Mapping[str, tuple[tuple[Grant, frozenset[str]], ...]]
    fences: Mapping[str, Fence]
    facts: tuple[F.Fact, ...]
    matched: Mapping[int, int]

    def members(self, compiled: CompiledRules, universe_of: Mapping[str, frozenset[str]]) -> frozenset[str]:
        """The agent's members: the union of its lines, minus the shared ``except``, kept to its labels,
        minus every fence it does not name. ``universe_of`` is label to its items."""
        got: set[str] = set()
        for _, items in self.sees.get(compiled.agent, ()):
            got |= items
        keep: set[str] = set()
        for lb in compiled.labels:
            keep |= universe_of.get(lb, frozenset())
        got &= keep
        for text, fence in self.fences.items():
            if text not in compiled.select.private:
                got -= fence.items
        return frozenset(got)


def facts_by_subject(facts: Iterable[F.Fact]) -> dict[str, tuple[F.Fact, ...]]:
    out: dict[str, list[F.Fact]] = defaultdict(list)
    for f in facts:
        out[f.subject].append(f)
    return {k: tuple(v) for k, v in out.items()}


def owner_facts(store: Store, home: Home | None = None) -> dict[str, tuple[F.Fact, ...]]:
    """The facts the owner's selectors read: the store's note and export facts and the owner's log."""
    from .resolve import store_facts

    every: list[F.Fact] = list(store_facts(store))
    if home is not None:
        every.extend(L.read(home, store.meta.store_id).owner_facts)
    return facts_by_subject(every)


def owner_pass(
    store: Store,
    files: Mapping[str, str],
    *,
    facts: Facts | None = None,
    as_of: str | None = None,
    selection: S.Selection | None = None,
) -> OwnerPass:
    """Run the rules text over the whole store as the owner sees it (spec 3.5: ``private`` and ``sees`` are
    the owner's policy over all data). Lifecycle lines add their facts before the next line runs, so a
    ``tag`` term reads the lines above it and never the lines below."""
    at = as_of or now()
    sel = selection or S.for_owner(store, facts or {}, at, ids_files=R.ids_files(files))
    digest = applied_digest(files)
    sees: dict[str, list[tuple[Grant, frozenset[str]]]] = defaultdict(list)
    fences: dict[str, Fence] = {}
    produced: list[F.Fact] = []
    matched: dict[int, int] = {}
    for run in R.run_order(files):
        st = run.statement
        if not R.takes_effect(run):
            continue
        if isinstance(st, R.AgentSees):
            items = R.select(st.expr, sel)
            if st.except_ is not None:
                items -= R.select(st.except_, sel)
            grant = Grant(st.agent, run.file, run.number, st.private, st.expr, st.except_)
            sees[st.agent].append((grant, items))
            matched[run.seq] = len(items)
        elif isinstance(st, R.Private):
            text = R.print_selector(st.selector)
            items = sel.match(st.selector)
            old = fences.get(text)
            if old is not None:
                fences[text] = replace(old, lines=(*old.lines, run.number))
            else:
                origin = "home" if run.file == HOME else run.file
                fences[text] = Fence(text, origin, (run.number,), items)
            matched[run.seq] = len(items)
        elif R.is_lifecycle(st):
            produced.extend(R.run_lifecycle([run], sel, digest, matched=matched))
    return OwnerPass(
        {a: tuple(v) for a, v in sees.items()},
        fences,
        tuple(produced),
        matched,
    )


def select_members(
    store: Store,
    spec: SelectSpec,
    labels: Iterable[str],
    *,
    facts: Facts | None = None,
    as_of: str | None = None,
    fences: Mapping[str, frozenset[str]] | None = None,
    ids_files: Mapping[str, str] | None = None,
) -> frozenset[str]:
    """The members ``[region.select]`` gives, computed by the owner (lane C's region code calls this at
    ``region add`` and ``refresh``, then writes ``SEES`` links exactly as today): the items of ``labels``
    that match some ``any`` entry and no ``except`` entry, minus every fence (selector text to items)
    whose selector ``spec.private`` does not name. The scope's own ``exclude``, if any, is the caller's.
    ``facts`` are the facts tag and badge terms read. Over a scope file alone there is no line order, so
    a tag term reads every fact given; for a compiled scope, ``members_for`` is exact (it keeps 3.5's
    "lines above only") and this agrees with it whenever the tag lines a ``sees`` line uses sit above it."""
    sel = S.for_owner(store, facts or {}, as_of or now(), ids_files=ids_files)
    return members_of(spec, labels, sel, fences or {})


def members_for(
    store: Store,
    files: Mapping[str, str],
    agent: str,
    *,
    facts: Facts | None = None,
    as_of: str | None = None,
) -> frozenset[str]:
    """The members of ``agent``'s compiled scope under the rules text ``files`` (the text in force:
    ``log.applied_rules(...).files``): what the region code writes as ``SEES`` links at ``region add`` and
    ``refresh``. It runs the whole text in line order (``owner_pass``), so a ``tag`` term in a ``sees``
    line reads the tag lines above it and never those below, which ``select_members`` over the scope
    file alone cannot know. ``facts``: ``owner_facts(store, home)``. An agent with no ``sees`` line has
    no members."""
    compiled = compile_scopes(files, store.schema).get(agent)
    if compiled is None:
        return frozenset()
    passed = owner_pass(store, files, facts=facts, as_of=as_of)
    return passed.members(compiled, _universe(store))


def members_of(
    spec: SelectSpec, labels: Iterable[str], sel: S.Selection, fences: Mapping[str, frozenset[str]]
) -> frozenset[str]:
    """``select_members`` over a selection already built (the pure part)."""
    got: set[str] = set()
    for body in spec.any:
        expr, exc = parse_body(body)
        items = R.select(expr, sel)
        if exc is not None:
            items -= R.select(exc, sel)
        got |= items
    for body in spec.except_:
        expr, exc = parse_body(body)
        items = R.select(expr, sel)
        if exc is not None:
            items -= R.select(exc, sel)
        got -= items
    keep: set[str] = set()
    for lb in labels:
        keep |= sel.label_ids(lb)
    got &= keep
    for text, items in fences.items():
        if text not in spec.private:
            got -= items
    return frozenset(got)


# Applied texts ------------------------------------------------------------------------------------------


def ordered(files: Mapping[str, str]) -> dict[str, str]:
    """``files`` in the order the log keeps them: folder files (in the order given), then home."""
    out = {k: v for k, v in files.items() if k != HOME}
    out[HOME] = files.get(HOME, "")
    return out


def applied_digest(files: Mapping[str, str]) -> str:
    """The digest the log gives this text when it is applied (``record_rules``)."""
    pairs = list(ordered(files).items())
    return hashlib.sha256(F.canonical(pairs).encode("utf-8")).hexdigest()


def as_applied(files: Mapping[str, str], seq: int = 0) -> L.AppliedRules:
    """A candidate text as the resolver reads an applied one (``preview`` passes it to ``gather``)."""
    fs = ordered(files)
    return L.AppliedRules(seq, applied_digest(fs), fs)


def _program(text: str) -> R.Program:
    return R.parse(text)


def line_diff(old: str, new: str) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """Home-file line numbers added (in ``new``) and removed (from ``old``), by canonical statement text."""
    o = {R.print_statement(s) for _, s, _ in _program(old).numbered()}
    n = {R.print_statement(s) for _, s, _ in _program(new).numbered()}
    added = tuple(num for num, s, _ in _program(new).numbered() if R.print_statement(s) not in o)
    removed = tuple(num for num, s, _ in _program(old).numbered() if R.print_statement(s) not in n)
    return added, removed


# Preview ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class WideningLine:
    """One reason a text widens: part 1's syntactic finding (``kind`` as ``rules.Widening``), an
    ``adopted`` folder line, or a measured gain (``members-gained``, ``fence-released``)."""

    kind: str
    file: str
    line: int
    message: str


@dataclass(frozen=True)
class AgentChange:
    """What one agent's compiled region gains and loses (owner-level, computed from the store)."""

    agent: str
    before: frozenset[str]
    after: frozenset[str]

    @property
    def gained(self) -> frozenset[str]:
        return self.after - self.before

    @property
    def lost(self) -> frozenset[str]:
        return self.before - self.after


@dataclass(frozen=True)
class RegionChange:
    """What the candidate text changes in one stored region's lifecycle view."""

    region: str
    outdated: frozenset[str]  # newly outdated
    live: frozenset[str]  # back to live
    tier: frozenset[str]  # tier changed
    decision: frozenset[str]  # decision badge changed

    def counts(self) -> dict[str, int]:
        return {
            "outdated": len(self.outdated),
            "live": len(self.live),
            "tier": len(self.tier),
            "decision": len(self.decision),
        }


@dataclass(frozen=True)
class Idle:
    """A line that does nothing in one region, and why (``rules check`` prints these)."""

    file: str
    line: int
    region: str
    reason: str

    def __str__(self) -> str:
        where = "" if self.file == HOME else f" of {self.file}"
        return f"line {self.line}{where} does nothing in region {self.region}: it {self.reason}."


@dataclass(frozen=True)
class Preview:
    """Everything ``apply`` would do, computed and nothing written."""

    files: Mapping[str, str]
    digest: str
    previous: L.AppliedRules | None
    added: tuple[int, ...]
    removed: tuple[int, ...]
    scopes: Mapping[str, CompiledRules]
    scopes_removed: tuple[str, ...]
    fences: Mapping[str, Fence]
    fences_before: Mapping[str, Fence]
    agents: tuple[AgentChange, ...]
    regions: tuple[RegionChange, ...]
    widening: tuple[WideningLine, ...]
    idle: tuple[Idle, ...] = field(default=())
    narrowed: tuple[str, ...] = field(default=())  # the stored regions ``apply`` took fenced items out of

    @property
    def widens(self) -> bool:
        return bool(self.widening)

    @property
    def unchanged(self) -> bool:
        return self.previous is not None and self.previous.digest == self.digest

    @property
    def fences_changed(self) -> bool:
        return _fence_map(self.fences) != _fence_map(self.fences_before)

    @property
    def fences_lifted(self) -> bool:
        """Whether an item a fence kept out is no longer fenced: it may join a region again, and only
        ``edgewise region refresh`` (with ``--widen``) lets it."""
        kept: set[str] = set()
        for fence in self.fences.values():
            kept |= fence.items
        return any(not fence.items <= kept for fence in self.fences_before.values())

    @property
    def fences_gone(self) -> tuple[Fence, ...]:
        """The fences of the rules in force whose ``private`` line this text no longer has (by selector),
        in selector order. ``apply`` lifts each one the store holds as the rules wrote it. Every one of
        them is in ``widening`` when it fenced an item (``fence-released``), so none goes without the
        owner's ``widen``."""
        return tuple(f for text, f in sorted(self.fences_before.items()) if text not in self.fences)

    @property
    def needs_refresh(self) -> bool:
        """Whether a stored region is out of line in a way only ``edgewise region refresh`` fixes: an item
        a fence released, a compiled scope removed, or an agent's scope changed. A fence that only grew
        needs none: ``apply`` takes its items out of the stored regions at once (``region.narrow``), so a
        server never meets a region that shows what the fence keeps out."""
        return self.fences_lifted or bool(self.scopes_removed) or bool(self.agents_changed)

    @property
    def agents_changed(self) -> tuple[str, ...]:
        return tuple(a.agent for a in self.agents if a.before != a.after)

    def counts(self) -> dict[str, dict[str, int]]:
        """Per region (and per compiled agent), per field, the items gained or lost: the receipt's counts."""
        out = {r.region: r.counts() for r in self.regions}
        for a in self.agents:
            out[f"agent:{a.agent}"] = {"gained": len(a.gained), "lost": len(a.lost)}
        return out

    def report(self) -> str:
        """The preview as the owner reads it: counts, never item content."""
        out = [f"rules {self.digest[:12]}: {len(self.added)} lines added, {len(self.removed)} removed"]
        for r in self.regions:
            c = r.counts()
            if any(c.values()):
                out.append(
                    f"  {r.region}: {c['outdated']} newly outdated, {c['live']} back to live, "
                    f"{c['tier']} badge changes, {c['decision']} decision changes"
                )
        for a in self.agents:
            if a.before != a.after:
                out.append(
                    f"  {a.agent} sees {len(a.after)} (was {len(a.before)}): +{len(a.gained)} -{len(a.lost)}"
                )
        for w in self.widening:
            out.append(f"  widens: {w.message}")
        for i in self.idle:
            out.append(f"  {i}")
        if self.narrowed:
            n = len(self.narrowed)
            out.append(f"  fenced items left {n} stored {'region' if n == 1 else 'regions'} at once")
        if self.needs_refresh:
            out.append("  then run `edgewise region refresh`")
            if self.fences_lifted:
                out.append(
                    "  items a lifted fence released stay out of every stored region until you run "
                    "`edgewise region refresh --widen`"
                )
        return "\n".join(out)


def _fence_map(fences: Mapping[str, Fence]) -> dict[str, frozenset[str]]:
    return {k: f.items for k, f in fences.items()}


def _hidden_reason(stmt: R.Statement, ctx: RegionContext, vis: S.Visibility) -> str | None:
    """Why a line cannot match in a region whatever the data, or None. Static: read from the scope."""
    sels: list[R.Selector] = []
    match stmt:
        case R.RedirectAlong(type=t):
            if not vis.link_pairs(t):
                return f"follows {t} links, which this region does not show"
            return None
        case _:
            expr = getattr(stmt, "expr", None)
            if isinstance(expr, R.SelExpr):
                sels.extend(expr.positives)
            sel = getattr(stmt, "selector", None)
            if sel is not None and not isinstance(sel, R.SelExpr):
                sels.append(sel)
    for s in sels:
        match s:
            case R.SelWhere(prop=prop):
                having = [lb for lb, spec in vis.schema.labels.items() if prop in spec.properties]
                if having and not any(vis.shows(lb, prop) for lb in having):
                    return f"uses {' and '.join(f'{lb}.{prop}' for lb in having)}, which this region hides"
            case R.SelProject(key=key):
                if f"{S.PROJECT_LABEL}:{S.nfc(key)}" not in ctx.members:
                    return f"names project {key}, which is not in this region"
            case R.SelLabel(label=label):
                if label not in vis.labels:
                    return f"names label {label}, which this region does not show"
    return None


def _lifecycle_view(
    ctx: RegionContext,
    home: Home,
    as_of: str,
    state: L.LogState,
    applied: L.AppliedRules | None,
    matched: dict[int, int] | None,
    stored: Sequence[F.Fact],
) -> Any:
    from .resolve import compute, gather

    def engine(
        app: L.AppliedRules, region: RegionContext, facts: Mapping[str, tuple[F.Fact, ...]], at: str
    ) -> list[F.Fact]:
        lines = R.lifecycle_lines(app.files, app.digest)
        if not lines:
            return []
        sel = S.for_region(
            region.store, region.scope, region.id, region.members, facts, at, ids_files=R.ids_files(app.files)
        )
        return R.run_lifecycle(lines, sel, app.digest, matched=matched)

    if applied is None:
        facts = gather(ctx, home, as_of, state=state, applied=None, stored=stored)
        if state.rules_entry is None:
            return compute(ctx.id, ctx.members, facts, as_of)
        facts = gather(ctx, home, as_of, state=state, evaluate=engine, stored=stored)
        return compute(ctx.id, ctx.members, facts, as_of)
    facts = gather(ctx, home, as_of, state=state, applied=applied, evaluate=engine, stored=stored)
    return compute(ctx.id, ctx.members, facts, as_of)


def _region_change(region_id: str, before: Any, after: Any) -> RegionChange:
    def diff(a: Mapping[str, Any], b: Mapping[str, Any]) -> frozenset[str]:
        return frozenset(k for k in set(a) | set(b) if a.get(k) != b.get(k))

    return RegionChange(
        region_id,
        frozenset(set(after.outdated) - set(before.outdated)),
        frozenset(set(before.outdated) - set(after.outdated)),
        diff(before.tier, after.tier),
        frozenset(before.decision ^ after.decision),
    )


def held_lines(files: Mapping[str, str]) -> list[tuple[str, int, str]]:
    """Folder-file lines that wait for the owner: (file, line number, canonical text)."""
    out: list[tuple[str, int, str]] = []
    for run in R.run_order(files):
        if run.origin == "folder" and not R.takes_effect(run):
            out.append((run.file, run.number, R.print_statement(run.statement)))
    return out


def _widening(
    prev_files: Mapping[str, str],
    files: Mapping[str, str],
    agents: Sequence[AgentChange],
    fences_before: Mapping[str, Fence],
    fences: Mapping[str, Fence],
    known_agents: Iterable[str] = (),
) -> tuple[WideningLine, ...]:
    out: list[WideningLine] = []
    names = list(dict.fromkeys([*prev_files, *files]))
    for name in names:
        old, new = prev_files.get(name), files.get(name, "")
        if name != HOME and name not in files:
            # A folder file that left: its lines were narrowing; losing them widens like removing them.
            new = ""
        for wd in R.widening(_program(old) if old is not None else None, _program(new)):
            if name != HOME and not wd.removed:
                continue  # a folder file's new widening lines are held: they do nothing until adopted
            out.append(WideningLine(wd.kind, name, wd.line, f"{name} line {wd.line}: {wd.reason}"))
    # Adoption: a home line that copies a folder line still held.
    old_home = {R.print_statement(s) for _, s, _ in _program(prev_files.get(HOME, "")).numbered()}
    held = {text: (f, n) for f, n, text in held_lines(files)}
    for num, st, _ in _program(files.get(HOME, "")).numbered():
        text = R.print_statement(st)
        if text in held and text not in old_home:
            f, n = held[text]
            out.append(WideningLine("adopted", HOME, num, f"home line {num} adopts {f} line {n} (`{text}`)"))
    # Measured: whatever the syntax says, any agent gaining an item or any fenced item released widens.
    for a in agents:
        if a.gained:
            out.append(
                WideningLine("members-gained", HOME, 0, f"{a.agent} would see {len(a.gained)} more items")
            )
    for text, fence in fences_before.items():
        now_items = fences[text].items if text in fences else frozenset()
        released = fence.items - now_items
        if released:
            out.append(
                WideningLine(
                    "fence-released",
                    fence.origin,
                    fence.lines[0],
                    f"private {text} would release {len(released)} items",
                )
            )
    seen: set[tuple[str, str, int]] = set()
    unique: list[WideningLine] = []
    for w in out:
        if (w.kind, w.file, w.line) not in seen or w.line == 0:
            seen.add((w.kind, w.file, w.line))
            unique.append(w)
    return tuple(unique)


def _agent_members(
    store: Store,
    compiled: Mapping[str, CompiledRules],
    pass_: OwnerPass,
    universe: Mapping[str, frozenset[str]],
) -> dict[str, frozenset[str]]:
    return {a: pass_.members(c, universe) for a, c in compiled.items()}


def _universe(store: Store) -> dict[str, frozenset[str]]:
    out: dict[str, frozenset[str]] = {}
    for label in store.schema.labels:
        out[label] = frozenset(str(r["id"]) for r in store.run(f"MATCH (n:`{label}`) RETURN n._id AS id"))
    return out


def preview(
    store: Store,
    home: Home,
    files: Mapping[str, str],
    *,
    scopes: Sequence[CompiledScope] = (),
    as_of: str | None = None,
    state: L.LogState | None = None,
) -> Preview:
    """What applying ``files`` would do, against the rules in force. Writes nothing.

    ``scopes`` are the scopes of the stored regions to diff (each opened against its stored members, so a
    region whose members drifted fails here as it fails everywhere). The agent diff is computed for every
    agent either text compiles a scope for. Raises ``rules.RulesError`` when the text does not parse."""
    from .resolve import RegionContext, store_facts

    at = as_of or now()
    fs = ordered(files)
    for _ in R.run_order(fs):  # parse everything first: a bad text fails before any work
        pass
    sid = store.meta.store_id
    state = state if state is not None else L.read(home, sid)
    prev = L.applied_rules(home, sid, state)
    prev_files: Mapping[str, str] = prev.files if prev is not None else {HOME: ""}
    stored = store_facts(store)
    base = facts_by_subject([*stored, *state.owner_facts])
    universe = _universe(store)
    all_ids = frozenset().union(*universe.values()) if universe else frozenset()

    def run(text_files: Mapping[str, str]) -> OwnerPass:
        sel = S.for_owner(store, base, at, ids_files=R.ids_files(text_files), members=all_ids)
        return owner_pass(store, text_files, as_of=at, selection=sel)

    old_pass, new_pass = run(prev_files), run(fs)
    old_c = compile_scopes(prev_files, store.schema)
    new_c = compile_scopes(fs, store.schema)
    old_m = _agent_members(store, old_c, old_pass, universe)
    new_m = _agent_members(store, new_c, new_pass, universe)
    agents = tuple(
        AgentChange(a, old_m.get(a, frozenset()), new_m.get(a, frozenset())) for a in sorted({*old_m, *new_m})
    )
    changes: list[RegionChange] = []
    idle: list[Idle] = []
    new_applied = as_applied(fs, (prev.seq + 1) if prev is not None else 1)
    by_seq = {r.seq: r for r in R.run_order(fs)}
    for scope in scopes:
        ctx = RegionContext.open(store, scope)
        before = _lifecycle_view(ctx, home, at, state, None, None, stored)
        matched: dict[int, int] = {}
        after = _lifecycle_view(ctx, home, at, state, new_applied, matched, stored)
        changes.append(_region_change(ctx.id, before, after))
        vis = S.Visibility.of_scope(scope)
        for seq, n in sorted(matched.items()):
            if n:
                continue
            r = by_seq[seq]
            reason = _hidden_reason(r.statement, ctx, vis) or "matches nothing"
            idle.append(Idle(r.file, r.number, ctx.id, reason))
    added, removed = line_diff(prev_files.get(HOME, ""), fs[HOME])
    return Preview(
        files=fs,
        digest=applied_digest(fs),
        previous=prev,
        added=added,
        removed=removed,
        scopes=new_c,
        scopes_removed=tuple(sorted(set(old_c) - set(new_c))),
        fences=new_pass.fences,
        fences_before=old_pass.fences,
        agents=agents,
        regions=tuple(changes),
        widening=_widening(prev_files, fs, agents, old_pass.fences, new_pass.fences),
        idle=tuple(idle),
    )


# Apply, undo, adopt -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Applied:
    """What ``apply`` did: the log entry, the preview it acted on, the scope files written and removed, the
    fence rows (written when the store can take them, else for the caller to write) and the ids of the
    fences whose ``private`` lines are gone (lifted when ``fences_written``, else for the caller to lift
    with ``Store.remove_fence``)."""

    entry: L.LogEntry | None
    preview: Preview
    written: tuple[Path, ...]
    removed: tuple[Path, ...]
    fence_rows: tuple[dict[str, Any], ...]
    fences_written: bool
    lifted: tuple[str, ...] = ()

    @property
    def needs_refresh(self) -> bool:
        return self.preview.needs_refresh


FENCE_COUNTS: Final = "fences"  # the receipt's counts key for what an apply did to the store's fences


def _rules_origin(origin: Any) -> bool:
    """Whether a fence's origin names a rules file: the owner's home file, or ``folder:<path>``."""
    if not isinstance(origin, str):
        return False
    folder = F.FOLDER_RULES_PREFIX
    return origin == HOME or (origin.startswith(folder) and len(origin) > len(folder))


def _rule_made(store: Store, gone: Sequence[Fence]) -> dict[str, frozenset[str]]:
    """Of ``gone`` (fences whose ``private`` lines are gone), each one the store holds as a rules apply
    wrote it, by id, with every item it fences now (those it links and those it names that the store did
    not hold). A stored fence is the rules' when its id and selector are the gone fence's (``Fence.id`` is
    its selector's digest) and its origin names a rules file. Any other fence, such as the importer's
    front-matter fence, a graph import's or one written by hand, is never lifted by a rules apply, even
    one that shares the id. Read in one statement, by id."""
    if not gone:
        return {}
    from ..store import FENCE_LABEL, FENCES

    want = {f.id: f for f in gone}
    # One statement per piece of ids (a rules file can lift thousands of ``private`` lines). A fence's row
    # is grouped on the fence itself, so each fence lands in exactly one piece and its items are whole.
    rows = run_chunked(
        store.run,
        f"MATCH (g:{FENCE_LABEL}) WHERE g.id IN $ids OPTIONAL MATCH (g)-[:{FENCES}]->(n) "
        "RETURN g.id AS id, g.selector AS selector, g.origin AS origin, g.absent AS absent, "
        "collect(n._id) AS items",
        {},
        "ids",
        sorted(want),
    )
    out: dict[str, frozenset[str]] = {}
    for r in rows:
        fence = want.get(str(r["id"]))
        if fence is None or r["selector"] != fence.selector or not _rules_origin(r["origin"]):
            continue
        out[fence.id] = frozenset(str(i) for i in [*r["items"], *(r["absent"] or [])])
    return out


def _fence_counts(pv: Preview, lifted: Sequence[str], released: int) -> dict[str, int]:
    """What an apply did to the store's fences, for its receipt: fences added (a new ``private``
    selector), changed (the same selector matching other items), lifted (a ``private`` line gone, its
    fence taken out of the store) and the items no fence holds any more because of those lifts."""
    before = pv.fences_before
    return {
        "added": sum(1 for text in pv.fences if text not in before),
        "changed": sum(
            1 for text, f in pv.fences.items() if text in before and f.items != before[text].items
        ),
        "lifted": len(lifted),
        "released": released,
    }


def _narrow_regions(store: Store, scopes: Sequence[CompiledScope]) -> tuple[str, ...]:
    """Take every item the fences now keep out of each stored region of ``scopes`` that still shows one,
    and return those regions' ids. Narrowing never widens anything and needs no ``refresh`` (``region add``
    and ``serve`` do the same), so a link whose region a new fence reached keeps serving, minus the fenced
    items, instead of refusing until the owner refreshes. The store must be writable."""
    from .. import region

    done: list[str] = []
    for scope in scopes:
        found = region.load(store, scope.region_id)
        if found is None or found.rule_digest != scope.rule_digest:
            continue  # nothing stored for this rule: a served region is made by ``region add``
        if region.fences_for(store, scope) & frozenset(region.members(store, found.id)):
            region.narrow(store, scope)
            done.append(found.id)
    return tuple(done)


def apply(
    store: Store,
    home: Home,
    files: Mapping[str, str],
    *,
    widen: bool = False,
    scopes: Sequence[CompiledScope] = (),
    as_of: str | None = None,
    human: str = "owner",
) -> Applied:
    """Apply ``files`` (spec 3.6): preview; a widening text without ``widen=True`` raises ``Widens``
    carrying the preview and writes nothing; else fences (when they changed and the store can take them),
    then the compiled scope files, then one owner ``RULES`` entry and its receipt (with per-region counts)
    through the lifecycle log. Applying the text already in force records nothing.

    Fences: every ``private`` selector's fence is written (``Store.add_fences`` with ``replace``), then
    every fence whose ``private`` line is gone is lifted (``Store.remove_fence``, the one way a fence
    leaves the store), if the rules wrote it (``_rule_made``): a fence made any other way stays. Writing
    comes first, so a stop between the two leaves more fenced, never less. A lift is a widening
    (``fence-released``), so it needs ``widen``, and it adds no member to a stored region: a region
    written or narrowed while the fence stood withholds what it kept out, so every reader goes on hiding
    a released item until ``edgewise region refresh --widen`` and serves it after, all together. (A region
    stored before the fence and never narrowed still holds the item; it was refused while the fence
    stood, and serves its stored members again at once.) The receipt's counts carry, under ``fences``,
    how many fences were added, changed and lifted and how many items no fence holds any more."""
    pv = preview(store, home, files, scopes=scopes, as_of=as_of)
    if pv.widens and not widen:
        raise Widens(pv)
    rows = tuple(f.row() for f in pv.fences.values())
    fences_written = False
    lift = _rule_made(store, pv.fences_gone)
    lifted: list[str] = []
    counts: dict[str, dict[str, int]] = dict(pv.counts())
    if pv.fences_changed:
        add = getattr(store, "add_fences", None)
        remove = getattr(store, "remove_fence", None)
        if callable(add) and callable(remove) and not store.read_only:
            add(list(rows), replace=True)
            lifted = [fence_id for fence_id in sorted(lift) if remove(fence_id)]
            fences_written = True
            freed: set[str] = set()
            for fence_id in lifted:
                freed |= lift[fence_id]
            released = len(freed - store.fenced_ids()) if freed else 0
            counts[FENCE_COUNTS] = _fence_counts(pv, lifted, released)
            narrowed = _narrow_regions(store, scopes)
            if narrowed:
                pv = replace(pv, narrowed=narrowed)
    written: list[Path] = []
    for agent, compiled in pv.scopes.items():
        path = scope_path(home, agent)
        data = compiled.text.encode("utf-8")
        if not path.exists() or path.read_bytes() != data:
            durable.replace(path, data, full=False)
            written.append(path)
    gone: list[Path] = []
    for agent in pv.scopes_removed:
        path = scope_path(home, agent)
        if path.exists():
            path.unlink()
            gone.append(path)
    entry = None
    if not pv.unchanged:
        entry = L.record_rules(
            home,
            store.meta.store_id,
            pv.files,
            added=pv.added,
            removed=pv.removed,
            counts=counts,
            human=human,
        )
    from ..region_index import purge_hidden  # never raises: a purge never fails the apply

    purge_hidden(store, home)
    to_lift = tuple(lifted) if fences_written else tuple(sorted(lift))
    return Applied(entry, pv, tuple(written), tuple(gone), rows, fences_written, to_lift)


def history(home: Home, store_id: str, state: L.LogState | None = None) -> list[L.AppliedRules]:
    """Every rules text applied to this store, oldest first, each read back and checked by its digest."""
    state = state if state is not None else L.read(home, store_id)
    out: list[L.AppliedRules] = []
    for i, e in enumerate(state.entries):
        if e.kind == "RULES":
            got = L.applied_rules(home, store_id, replace(state, entries=state.entries[: i + 1]))
            assert got is not None
            out.append(got)
    return out


def previous_text(home: Home, store_id: str) -> dict[str, str]:
    """The text in force before the last apply (an empty home file before the first)."""
    applied = history(home, store_id)
    if len(applied) < 2:
        return {HOME: ""}
    return dict(applied[-2].files)


def undo(
    store: Store,
    home: Home,
    *,
    widen: bool = False,
    scopes: Sequence[CompiledScope] = (),
    as_of: str | None = None,
) -> Applied:
    """Restore the previous program: apply the text in force before the last apply, as a new entry (the
    log keeps both). Undoing a narrowing line widens, so it takes ``widen=True`` like any widening."""
    return apply(
        store, home, previous_text(home, store.meta.store_id), widen=widen, scopes=scopes, as_of=as_of
    )


def adopt(files: Mapping[str, str], folder: str, lines: Sequence[int] | None = None) -> dict[str, str]:
    """A new text in which the home file adopts the held lines of ``folder`` (all, or the given line
    numbers of that file): each is appended to the home file under a comment naming where it came from.
    The folder file is left as it is (it travels with the folder). Apply the result with ``widen=True``
    after reading its preview: adopting is widening by definition (3.6)."""
    fs = ordered(files)
    if folder not in fs or folder == HOME:
        raise SelectError(f"{folder!r} is not a folder rules file of this text")
    held = [(n, text) for f, n, text in held_lines(fs) if f == folder and (lines is None or n in lines)]
    if lines is not None:
        missing = sorted(set(lines) - {n for n, _ in held})
        if missing:
            raise SelectError(f"{folder} line {missing[0]} is not a held line")
    home = fs[HOME]
    have = {R.print_statement(s) for _, s, _ in _program(home).numbered()}
    add = [text for _, text in held if text not in have]
    if not add:
        return fs
    sep = "" if not home or home.endswith("\n") else "\n"
    block = f"# adopted from {folder}\n" + "".join(f"{t}\n" for t in add)
    fs[HOME] = home + sep + block
    _program(fs[HOME])  # the result parses, or this raises
    return fs


__all__ = [
    "DEFAULT_LIMITS",
    "FENCE_COUNTS",
    "LIMIT_KEYS",
    "SCOPES_DIR",
    "SELECT_KEYS",
    "AgentChange",
    "Applied",
    "CompiledRules",
    "Fence",
    "Grant",
    "Idle",
    "OwnerPass",
    "Preview",
    "RegionChange",
    "SelectError",
    "SelectSpec",
    "WideningLine",
    "Widens",
    "adopt",
    "applied_digest",
    "apply",
    "as_applied",
    "body_text",
    "compile_scopes",
    "facts_by_subject",
    "grants",
    "held_lines",
    "history",
    "line_diff",
    "load_compiled",
    "members_for",
    "members_of",
    "ordered",
    "owner_facts",
    "owner_pass",
    "parse_body",
    "parse_selector",
    "preview",
    "previous_text",
    "scope_path",
    "select_members",
    "undo",
]
