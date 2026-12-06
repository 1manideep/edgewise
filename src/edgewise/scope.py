"""Scopes: what an agent may see. Everything outside a scope does not exist for that agent.

A scope file names the labels, the relationship types with the directions they may be followed in,
the properties per label, the limits per question, and optionally a ``[region]``: start nodes and a
depth. ``compile_scope`` checks it against a schema and produces a ``CompiledScope``, the only thing
the query builder and the walker consult.

The region rule is the part of a scope that decides which nodes exist for the agent: the start nodes,
the depth, the labels and the relationship types with their directions. A region is every node an
agent could walk to from a start node within the depth; a scope without ``[region]`` reaches every node
of its labels. The rule has a digest, and the region id (``<scope id>@<12 hex digits>``) is built from
it, so every grant of a scope shares one stored region and any change to the rule makes a new one.

A region may also name an ``exclude``: a second, smaller rule (its own start nodes, link types with
directions, and depth, through any label) whose nodes the region never enters. A crew region over a
store that also holds the owner's private project is the seven crew projects minus everything the
private project reaches through ``IN_PROJECT``, ``DECIDED_IN`` and ``FIXES``. Without it, any link
type the crew may follow (a ticket blocked by a private ticket, a person assigned in both) walks
straight in.

A scope may instead select its members by what they are, not by where a walk reaches: a
``[region.select]`` table of selector lines (``any``, ``except`` and ``private``, the rules grammar's
selectors, spec section 3.3), which ``edgewise rules apply`` writes into a compiled scope. Its region is
the items of the allowed labels that match an ``any`` line and no ``except`` line, computed by the owner
(``region.py``) and stored as ``SEES`` links like any other, so nothing that enforces a region changes. A
scope has start nodes or a selection, never both. The rule's canonical JSON gains ``select`` only when
the table is there, so every other rule keeps its digest, its region id and its grants.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    ValidationError,
    model_serializer,
    model_validator,
)

from .schema import Schema

Direction = Literal["out", "in"]
Allowed = Literal["out", "in", "both"]
MAX_DEPTH = 12
MAX_START = 64


class ScopeError(ValueError):
    """The scope file is not valid for this schema."""


class Limits(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    max_hops_per_session: int = Field(default=8, ge=0, le=1000)
    max_items_per_session: int = Field(default=25, ge=1, le=100_000)
    max_chars_per_session: int = Field(default=12_000, ge=1, le=10_000_000)
    max_items_per_call: int = Field(default=10, ge=1, le=1000)


class ExcludeSpec(BaseModel):
    """What a region never enters: every node this rule reaches from its own start nodes, through its
    link types in their directions, through any label, in at most ``depth`` steps."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    start: tuple[str, ...] = Field(min_length=1, max_length=MAX_START)
    depth: int = Field(ge=0, le=MAX_DEPTH)
    relationships: dict[str, Allowed] = Field(default_factory=dict)


class RegionSpec(BaseModel):
    """Where a region starts, how far it reaches, and what it never enters. Depth 0 is the start nodes
    alone."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    start: tuple[str, ...] = Field(min_length=1, max_length=MAX_START)
    depth: int = Field(ge=0, le=MAX_DEPTH)
    exclude: ExcludeSpec | None = None


class SelectRule(BaseModel):
    """A ``[region.select]`` table: ``any`` (``sees`` bodies; the region is their union), ``except``
    (bodies taken out of it) and ``private`` (the selectors of the fences this region is let through, from
    ``agent A sees private S`` lines). Every entry is in the canonical form the rules grammar prints, so
    one meaning has one spelling and one rule digest (``lifecycle.compile.SelectSpec`` checks it)."""

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    any: tuple[str, ...] = Field(min_length=1)
    except_: tuple[str, ...] = Field(default=(), alias="except")
    private: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _canonical(self) -> SelectRule:
        for key, entries in (("any", self.any), ("except", self.except_), ("private", self.private)):
            if len(set(entries)) != len(entries):
                raise ValueError(f"[region.select] {key} lists an entry twice")
        # Only a scope with a selection loads the rules grammar: every other scope never imports it.
        from .lifecycle.compile import SelectError, SelectSpec

        try:
            SelectSpec.from_toml(self.table())
        except SelectError as e:
            raise ValueError(str(e)) from e
        return self

    def table(self) -> dict[str, list[str]]:
        """The table as the scope file spells it (``except`` under its own name)."""
        return {"any": list(self.any), "except": list(self.except_), "private": list(self.private)}

    def rule(self) -> dict[str, list[str]]:
        """What the canonical rule JSON carries: each list sorted, since order means nothing in a union."""
        return {key: sorted(entries) for key, entries in self.table().items()}


def _pairs(relationships: Mapping[str, Allowed]) -> list[list[str]]:
    """``{"BLOCKS": "both"}`` as sorted ``[type, direction]`` pairs."""
    return sorted(
        [rel, d] for rel, allowed in relationships.items() for d in ("out", "in") if allowed in (d, "both")
    )


class Scope(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    description: str = ""
    labels: tuple[str, ...]
    relationships: dict[str, Allowed] = Field(default_factory=dict)
    properties: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    limits: Limits = Field(default_factory=Limits)
    region: RegionSpec | None = None
    select: SelectRule | None = None  # spelled ``[region.select]`` in the file; see ``_select_in_region``

    @model_validator(mode="before")
    @classmethod
    def _select_in_region(cls, data: Any) -> Any:
        """``[region.select]`` is read into ``select``: a selection is not a walk, so it has no place among
        a region's start, depth and exclude. A table with both start nodes and a selection is refused, so
        which rule decides the members is never a question."""
        if not isinstance(data, Mapping):
            return data
        if "select" in data:
            raise ValueError("write the selection as [region.select], not as a top-level select")
        region = data.get("region")
        if not isinstance(region, Mapping) or "select" not in region:
            return data
        rest = sorted(k for k in region if k != "select")
        unknown = [k for k in rest if k not in RegionSpec.model_fields]
        if unknown:
            raise ValueError(f"[region] has no key {unknown[0]!r}")
        if rest:
            raise ValueError(
                "a region either walks from start nodes or selects its members with [region.select], "
                f"not both (it also names {', '.join(rest)})"
            )
        out = {k: v for k, v in data.items() if k != "region"}
        out["select"] = region["select"]
        return out

    @model_serializer(mode="wrap")
    def _dump(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """Dumped as the file spells it: no ``select`` key at all without a selection (so every existing
        scope dumps, and its grants digest it, exactly as before), and ``region.select`` with one."""
        out: dict[str, Any] = handler(self)
        out.pop("select", None)
        if self.select is not None:
            out["region"] = {"select": self.select.table()}
        return out

    @property
    def rule(self) -> str:
        """The region rule as canonical JSON: start nodes, depth, labels, (type, direction) pairs, and
        the exclude rule when there is one (left out otherwise, so a rule without one keeps its digest).

        Properties and limits are left out on purpose. They change what an agent sees of a node and how
        much it may read, never which nodes exist for it, so they do not change the region.
        """
        body: dict[str, Any] = {
            "start": sorted(self.region.start) if self.region else None,
            "depth": self.region.depth if self.region else None,
            "labels": sorted(self.labels),
            "relationships": _pairs(self.relationships),
        }
        if self.region is not None and self.region.exclude is not None:
            ex = self.region.exclude
            body["exclude"] = {
                "start": sorted(ex.start),
                "depth": ex.depth,
                "relationships": _pairs(ex.relationships),
            }
        if self.select is not None:
            body["select"] = self.select.rule()
        return json.dumps(body, sort_keys=True, separators=(",", ":"))

    @property
    def rule_digest(self) -> str:
        return hashlib.sha256(self.rule.encode()).hexdigest()

    @property
    def region_id(self) -> str:
        return f"{self.id}@{self.rule_digest[:12]}"

    @classmethod
    def from_toml(cls, text: str) -> Scope:
        try:
            return cls.model_validate(tomllib.loads(text))
        except tomllib.TOMLDecodeError as e:
            raise ScopeError(f"the scope is not valid TOML: {e}") from e
        except ValidationError as e:
            first = e.errors()[0]
            where = ".".join(str(p) for p in first["loc"])
            raise ScopeError(f"{where}: {first['msg']}" if where else str(first["msg"])) from e

    @classmethod
    def load(cls, path: str | Path) -> Scope:
        return cls.from_toml(Path(path).read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Exclusion:
    """A compiled exclude rule: its start nodes, its depth, and the (type, direction) pairs it follows."""

    start: tuple[str, ...]
    depth: int
    edges: frozenset[tuple[str, Direction]]

    def types(self, direction: Direction) -> tuple[str, ...]:
        return tuple(sorted(t for t, d in self.edges if d == direction))


@dataclass(frozen=True)
class CompiledScope:
    id: str
    description: str
    schema: Schema
    labels: frozenset[str]
    edges: frozenset[tuple[str, Direction]]
    props: Mapping[str, tuple[str, ...]]
    limits: Limits
    start: tuple[str, ...] | None
    depth: int | None
    rule: str
    rule_digest: str
    region_id: str
    exclude: Exclusion | None = None
    select: SelectRule | None = None

    def visible_props(self, label: str) -> tuple[str, ...]:
        return self.props.get(label, ())

    def search_props(self, label: str) -> tuple[str, ...]:
        visible = set(self.visible_props(label))
        return tuple(p for p in self.schema.label(label).search if p in visible)

    def title_props(self, label: str) -> tuple[str, ...]:
        visible = set(self.visible_props(label))
        return tuple(p for p in self.schema.label(label).title if p in visible)

    def vector_sources(self, label: str) -> tuple[str | None, ...]:
        """Which vector indexes this scope may rank ``label`` by.

        ``None`` is the index over every embed property together; it is used only when all of them
        are visible. Otherwise each visible embed property is searched on its own, so a hidden
        property never shapes a score.
        """
        embed = self.schema.label(label).embed
        visible = set(self.visible_props(label))
        allowed = tuple(p for p in embed if p in visible)
        if not allowed:
            return ()
        if len(allowed) == len(embed):
            return (None,)
        return allowed

    def types(self, direction: Direction) -> tuple[str, ...]:
        return tuple(sorted(t for t, d in self.edges if d == direction))

    @property
    def all_types(self) -> frozenset[str]:
        return frozenset(t for t, _ in self.edges)

    def edge_ok(self, rel: str, direction: Direction, here: str, there: str) -> bool:
        """May an agent standing on a ``here`` node follow ``rel`` in ``direction`` to a ``there`` node?"""
        if (rel, direction) not in self.edges or here not in self.labels or there not in self.labels:
            return False
        spec = self.schema.relationships[rel]
        if direction == "out":
            return here in spec.from_ and there in spec.to
        return here in spec.to and there in spec.from_

    def summary(self) -> str:
        labels = join_words(sorted(self.labels))
        n = len(self.all_types)
        lim = self.limits
        return (
            f"You can see {labels}, follow {n} relationship type{'s' if n != 1 else ''}, and use up to "
            f"{lim.max_hops_per_session} hops, {lim.max_items_per_session} items and "
            f"{lim.max_chars_per_session} characters for this question."
        )


def compile_scope(scope: Scope, schema: Schema) -> CompiledScope:
    labels = list(scope.labels)
    if not labels:
        raise ScopeError(f"scope {scope.id} allows no labels")
    if len(set(labels)) != len(labels):
        raise ScopeError(f"scope {scope.id} lists a label twice")
    for label in labels:
        if label not in schema.labels:
            raise ScopeError(f"scope {scope.id} names the label {label!r}, which is not in the schema")

    edges = _edges(scope.id, scope.relationships, schema)

    props: dict[str, tuple[str, ...]] = {}
    for label, names in scope.properties.items():
        if label not in schema.labels:
            raise ScopeError(f"scope {scope.id} lists properties for {label!r}, which is not in the schema")
        if label not in labels:
            raise ScopeError(f"scope {scope.id} lists properties for {label}, which the scope does not allow")
        if len(set(names)) != len(names):
            raise ScopeError(f"scope {scope.id} lists a {label} property twice")
        spec = schema.label(label)
        for name in names:
            if name not in spec.properties:
                raise ScopeError(f"scope {scope.id}: {label} has no property {name!r}")
        if spec.key not in names:
            raise ScopeError(
                f"scope {scope.id}: {label} must show its key {spec.key!r}, because the key is part of "
                f"every {label} id"
            )
    for label in labels:
        spec = schema.label(label)
        chosen = set(scope.properties.get(label, spec.properties))
        props[label] = tuple(p for p in spec.properties if p in chosen)  # schema order

    start: tuple[str, ...] | None = None
    if scope.region is not None:
        if len(set(scope.region.start)) != len(scope.region.start):
            raise ScopeError(f"scope {scope.id} lists a start node twice")
        for node_id in scope.region.start:
            start_label = schema.label_of(node_id)
            if start_label is None:
                raise ScopeError(f"scope {scope.id}: the start {node_id!r} is not a node id like Project:ORB")
            if start_label not in labels:
                raise ScopeError(
                    f"scope {scope.id}: the start {node_id} is a {start_label}, a label the scope hides"
                )
        start = tuple(sorted(scope.region.start))
    exclude = _exclusion(scope, schema)

    return CompiledScope(
        id=scope.id,
        description=scope.description,
        schema=schema,
        labels=frozenset(labels),
        edges=edges,
        props=MappingProxyType(props),
        limits=scope.limits,
        start=start,
        depth=scope.region.depth if scope.region else None,
        rule=scope.rule,
        rule_digest=scope.rule_digest,
        region_id=scope.region_id,
        exclude=exclude,
        select=scope.select,
    )


def _link_set(relationships: Mapping[str, Allowed]) -> frozenset[tuple[str, Direction]]:
    """The (type, direction) pairs, ``both`` counted as ``out`` and ``in``."""
    pairs: set[tuple[str, Direction]] = set()
    for rel, allowed in relationships.items():
        if allowed in ("out", "both"):
            pairs.add((rel, "out"))
        if allowed in ("in", "both"):
            pairs.add((rel, "in"))
    return frozenset(pairs)


def _edges(
    scope_id: str, relationships: Mapping[str, Allowed], schema: Schema, where: str = ""
) -> frozenset[tuple[str, Direction]]:
    for rel in relationships:
        if rel not in schema.relationships:
            raise ScopeError(
                f"scope {scope_id}{where} names the relationship {rel!r}, which is not in the schema"
            )
    return _link_set(relationships)


def _exclusion(scope: Scope, schema: Schema) -> Exclusion | None:
    """Check and compile ``[region.exclude]``. Its start nodes may have any label of the schema (a
    region may exclude what it could never enter anyway), but none may be a start of the region."""
    if scope.region is None or scope.region.exclude is None:
        return None
    ex = scope.region.exclude
    if len(set(ex.start)) != len(ex.start):
        raise ScopeError(f"scope {scope.id} lists an excluded start node twice")
    for node_id in ex.start:
        if schema.label_of(node_id) is None:
            raise ScopeError(
                f"scope {scope.id}: the excluded start {node_id!r} is not a node id like Project:ORB"
            )
        if node_id in scope.region.start:
            raise ScopeError(f"scope {scope.id}: {node_id} is both a start node and excluded")
    edges = _edges(scope.id, ex.relationships, schema, where=" (in region.exclude)")
    return Exclusion(start=tuple(sorted(ex.start)), depth=ex.depth, edges=edges)


def link_pairs(scope: Scope) -> frozenset[tuple[str, Direction]]:
    """The (type, direction) pairs a scope allows, ``both`` counted as ``out`` and ``in``."""
    return _link_set(scope.relationships)


def narrowing_problem(old: Scope, new: Scope) -> str | None:
    """Why ``new`` is not a narrowing of ``old``, in a few plain words, or None when it is one.

    A narrowing keeps the scope id and allows nothing ``old`` does not: no new label, link direction,
    start node or property, no deeper region, no bigger budget. A region with a start never becomes a
    start-less one, which would reach every node of its labels, and it keeps out at least what the old
    region kept out: its exclude rule stays, with the same or more start nodes, depth and link
    directions. Each of these only removes nodes or fields, so the region and what an agent sees of it
    can only shrink.
    """
    if new.id != old.id:
        return f"the scope id changed from {old.id} to {new.id}"
    extra = sorted(set(new.labels) - set(old.labels))
    if extra:
        return f"it adds the label {extra[0]}"
    wider = sorted(link_pairs(new) - link_pairs(old))
    if wider:
        rel, direction = wider[0]
        return f"it allows {rel} {direction}, which the old scope does not"
    if old.region is not None:
        if new.region is None and new.select is not None:
            return "it selects its members where the old scope walked from start nodes"
        if new.region is None:
            return "it drops the start nodes, which would reach every node of its labels"
        added = sorted(set(new.region.start) - set(old.region.start))
        if added:
            return f"it adds the start node {added[0]}"
        if new.region.depth > old.region.depth:
            return f"its depth {new.region.depth} is more than {old.region.depth}"
        kept_out = _exclude_problem(old.region.exclude, new.region.exclude)
        if kept_out:
            return kept_out
    if old.region is None and new.region is not None and old.select is not None:
        return "it walks from start nodes where the old scope selected its members"
    selected = _select_problem(old.select, new.select)
    if selected:
        return selected
    for label in new.labels:
        before = old.properties.get(label)
        after = new.properties.get(label)
        if before is None:
            continue
        if after is None:
            return f"it shows every {label} property, where the old scope showed some"
        more = sorted(set(after) - set(before))
        if more:
            return f"it shows the {label} property {more[0]}"
    for name, value in new.limits.model_dump().items():
        if value > getattr(old.limits, name):
            return f"its {name} {value} is more than {getattr(old.limits, name)}"
    return None


def _exclude_problem(old: ExcludeSpec | None, new: ExcludeSpec | None) -> str | None:
    """Why ``new`` keeps out less than ``old``, or None. An exclude rule with more start nodes, more
    depth or more link directions reaches more nodes, so its region can only lose nodes."""
    if old is None:
        return None
    if new is None:
        return "it drops the exclude rule, so the region could enter what it never entered"
    gone = sorted(set(old.start) - set(new.start))
    if gone:
        return f"it no longer keeps out what {gone[0]} reaches"
    if new.depth < old.depth:
        return f"its exclude depth {new.depth} is less than {old.depth}"
    fewer = sorted(_link_set(old.relationships) - _link_set(new.relationships))
    if fewer:
        rel, direction = fewer[0]
        return f"its exclude rule no longer follows {rel} {direction}"
    return None


def _select_problem(old: SelectRule | None, new: SelectRule | None) -> str | None:
    """Why ``new``'s selection may let in what ``old``'s kept out, or None. A narrower selection keeps
    some of the old ``any`` lines, all of its ``except`` lines and some of its ``private`` lines: each
    only removes members. Anything else (a new ``any`` line, a dropped ``except``) is not provably
    narrower, so it is refused rather than guessed at."""
    if old is None:
        return None
    if new is None:
        return "it drops [region.select], which would reach every node of its labels"
    more = sorted(set(new.any) - set(old.any))
    if more:
        return f"its [region.select] adds the line {more[0]!r}"
    dropped = sorted(set(old.except_) - set(new.except_))
    if dropped:
        return f"its [region.select] no longer takes out {dropped[0]!r}"
    lifted = sorted(set(new.private) - set(old.private))
    if lifted:
        return f"its [region.select] lets in the private {lifted[0]!r}"
    return None


def load_scope(source: Scope | str | Path, schema: Schema) -> CompiledScope:
    scope = source if isinstance(source, Scope) else Scope.load(source)
    return compile_scope(scope, schema)


def join_words(items: Iterable[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``."""
    xs = list(items)
    if len(xs) <= 1:
        return "".join(xs)
    return ", ".join(xs[:-1]) + " and " + xs[-1]
