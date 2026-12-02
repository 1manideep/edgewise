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
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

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


class RegionSpec(BaseModel):
    """Where a region starts and how far it reaches. Depth 0 is the start nodes alone."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    start: tuple[str, ...] = Field(min_length=1, max_length=MAX_START)
    depth: int = Field(ge=0, le=MAX_DEPTH)


class Scope(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    description: str = ""
    labels: tuple[str, ...]
    relationships: dict[str, Allowed] = Field(default_factory=dict)
    properties: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    limits: Limits = Field(default_factory=Limits)
    region: RegionSpec | None = None

    @property
    def rule(self) -> str:
        """The region rule as canonical JSON: start nodes, depth, labels, and (type, direction) pairs.

        Properties and limits are left out on purpose. They change what an agent sees of a node and how
        much it may read, never which nodes exist for it, so they do not change the region.
        """
        pairs = sorted(
            [rel, d]
            for rel, allowed in self.relationships.items()
            for d in ("out", "in")
            if allowed in (d, "both")
        )
        body = {
            "start": sorted(self.region.start) if self.region else None,
            "depth": self.region.depth if self.region else None,
            "labels": sorted(self.labels),
            "relationships": pairs,
        }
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
            raise ScopeError(f"{where}: {first['msg']}") from e

    @classmethod
    def load(cls, path: str | Path) -> Scope:
        return cls.from_toml(Path(path).read_text(encoding="utf-8"))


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

    edges: set[tuple[str, Direction]] = set()
    for rel, allowed in scope.relationships.items():
        if rel not in schema.relationships:
            raise ScopeError(f"scope {scope.id} names the relationship {rel!r}, which is not in the schema")
        if allowed in ("out", "both"):
            edges.add((rel, "out"))
        if allowed in ("in", "both"):
            edges.add((rel, "in"))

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

    return CompiledScope(
        id=scope.id,
        description=scope.description,
        schema=schema,
        labels=frozenset(labels),
        edges=frozenset(edges),
        props=MappingProxyType(props),
        limits=scope.limits,
        start=start,
        depth=scope.region.depth if scope.region else None,
        rule=scope.rule,
        rule_digest=scope.rule_digest,
        region_id=scope.region_id,
    )


def link_pairs(scope: Scope) -> frozenset[tuple[str, Direction]]:
    """The (type, direction) pairs a scope allows, ``both`` counted as ``out`` and ``in``."""
    pairs: set[tuple[str, Direction]] = set()
    for rel, allowed in scope.relationships.items():
        if allowed in ("out", "both"):
            pairs.add((rel, "out"))
        if allowed in ("in", "both"):
            pairs.add((rel, "in"))
    return frozenset(pairs)


def narrowing_problem(old: Scope, new: Scope) -> str | None:
    """Why ``new`` is not a narrowing of ``old``, in a few plain words, or None when it is one.

    A narrowing keeps the scope id and allows nothing ``old`` does not: no new label, link direction,
    start node or property, no deeper region, no bigger budget. A region with a start never becomes a
    start-less one, which would reach every node of its labels. Each of these only removes nodes or
    fields, so the region and what an agent sees of it can only shrink.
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
        if new.region is None:
            return "it drops the start nodes, which would reach every node of its labels"
        added = sorted(set(new.region.start) - set(old.region.start))
        if added:
            return f"it adds the start node {added[0]}"
        if new.region.depth > old.region.depth:
            return f"its depth {new.region.depth} is more than {old.region.depth}"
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


def load_scope(source: Scope | str | Path, schema: Schema) -> CompiledScope:
    scope = source if isinstance(source, Scope) else Scope.load(source)
    return compile_scope(scope, schema)


def join_words(items: Iterable[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``."""
    xs = list(items)
    if len(xs) <= 1:
        return "".join(xs)
    return ", ".join(xs[:-1]) + " and " + xs[-1]
