"""Load and validate an Edgewise schema, and check importer rows against it.

The schema is the single source of truth for what a store may hold. Labels, relationship types and
property names from it are the only identifiers that are ever written into Cypher text, so every one
of them must match ``IDENT``. Agent input never becomes an identifier.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .visible import char_name, id_unsafe

IDENT = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,62}")
ANALYZER = re.compile(r"[a-z][a-z0-9-]{0,40}")
META_LABEL = "EdgewiseMeta"
# Names Edgewise keeps for its own nodes and links inside a store (regions: see region.py). A schema
# may not use them, so no scope can name them and no template can reach them.
RESERVED_LABEL_PREFIX = "Ew"
RESERVED_TYPES = frozenset({"SEES", "STARTS_AT"})
TEXT_TYPES = frozenset({"string", "text"})

PropType = Literal["string", "text", "datetime", "int", "float", "bool"]


class SchemaError(ValueError):
    """The schema file, or a row checked against it, is not valid."""


def check_ident(name: str, kind: str) -> str:
    if not isinstance(name, str) or not IDENT.fullmatch(name):
        raise SchemaError(
            f"{kind} {name!r} is not a valid name: "
            "use letters, digits and underscores, starting with a letter"
        )
    return name


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class StoreSpec(_Frozen):
    name: str
    embedding_model: str
    embedding_dimensions: int = Field(gt=0, le=4096)
    analyzer: str = "english"

    @field_validator("analyzer")
    @classmethod
    def _analyzer(cls, v: str) -> str:
        if not ANALYZER.fullmatch(v):
            raise ValueError(f"analyzer {v!r} is not a valid analyzer name")
        return v


class LabelSpec(_Frozen):
    key: str
    properties: dict[str, PropType]
    embed: tuple[str, ...] = ()
    search: tuple[str, ...] = ()
    title: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _fields(self) -> LabelSpec:
        for prop in self.properties:
            check_ident(prop, "property")
        if self.key not in self.properties:
            raise ValueError(f"key {self.key!r} is not one of the properties")
        if self.properties[self.key] != "string":
            raise ValueError(f"key {self.key!r} must be a string property")
        for group in ("embed", "search", "title"):
            names: tuple[str, ...] = getattr(self, group)
            if len(set(names)) != len(names):
                raise ValueError(f"{group} lists a property twice")
            for prop in names:
                if prop not in self.properties:
                    raise ValueError(f"{group} names {prop!r}, which is not one of the properties")
                if group != "title" and self.properties[prop] not in TEXT_TYPES:
                    raise ValueError(f"{group} names {prop!r}, which is not a string or text property")
        return self


class RelSpec(_Frozen):
    from_: tuple[str, ...] = Field(alias="from", min_length=1)
    to: tuple[str, ...] = Field(min_length=1)


class Schema(_Frozen):
    store: StoreSpec
    labels: dict[str, LabelSpec]
    relationships: dict[str, RelSpec]
    source: str = Field(default="", exclude=True, repr=False)

    @model_validator(mode="after")
    def _graph(self) -> Schema:
        if not self.labels:
            raise ValueError("the schema has no labels")
        for label in self.labels:
            check_ident(label, "label")
            if label == META_LABEL or label.startswith(RESERVED_LABEL_PREFIX):
                raise ValueError(
                    f"the label {label!r} is reserved: Edgewise keeps {META_LABEL} and labels starting "
                    f"with {RESERVED_LABEL_PREFIX} for itself"
                )
        for rel, spec in self.relationships.items():
            check_ident(rel, "relationship type")
            if rel in RESERVED_TYPES:
                raise ValueError(f"the relationship type {rel!r} is reserved for Edgewise regions")
            for end in (*spec.from_, *spec.to):
                if end not in self.labels:
                    raise ValueError(
                        f"relationship {rel} names the label {end!r}, which is not in the schema"
                    )
        names = [name for label in self.labels for name in self.index_names(label)]
        if len(set(names)) != len(names):
            raise ValueError("two labels or properties produce the same index name; rename one")
        return self

    # Loading -------------------------------------------------------------------------------------

    @classmethod
    def from_toml(cls, text: str) -> Schema:
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            raise SchemaError(f"the schema is not valid TOML: {e}") from e
        try:
            return cls.model_validate({**data, "source": text})
        except ValidationError as e:
            raise SchemaError(_plain(e)) from e

    @classmethod
    def load(cls, path: str | Path) -> Schema:
        return cls.from_toml(Path(path).read_text(encoding="utf-8"))

    @property
    def digest(self) -> str:
        """A stable hash of the schema's meaning (not its formatting)."""
        canon = json.dumps(self.model_dump(mode="json", by_alias=True), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canon.encode()).hexdigest()

    # Names ---------------------------------------------------------------------------------------

    def label(self, name: str) -> LabelSpec:
        spec = self.labels.get(name)
        if spec is None:
            raise SchemaError(f"Unknown label {name!r}.")
        return spec

    @staticmethod
    def node_id(label: str, key: str) -> str:
        return f"{label}:{key}"

    def label_of(self, node_id: str) -> str | None:
        """The label part of a node id, if it names a schema label."""
        label, sep, key = node_id.partition(":") if isinstance(node_id, str) else ("", "", "")
        if not sep or not key or label not in self.labels:
            return None
        return label

    def multi_embed(self, label: str) -> bool:
        return len(self.label(label).embed) > 1

    def index_names(self, label: str) -> list[str]:
        spec = self.label(label)
        names = [fulltext_index(label, f) for f in spec.search]
        if spec.embed:
            names.append(vector_index(label, None))
            if len(spec.embed) > 1:
                names.extend(vector_index(label, f) for f in spec.embed)
        return names

    # Rows ----------------------------------------------------------------------------------------

    def coerce_node(self, label: str, props: Mapping[str, Any]) -> dict[str, Any]:
        """Check one importer row and convert its values to the schema's types.

        Unknown properties are rejected, not dropped. ``None`` means the property is absent.
        """
        spec = self.label(label)
        out: dict[str, Any] = {}
        for name, value in props.items():
            if name not in spec.properties:
                raise SchemaError(f"{label} has no property {name!r}")
            if value is None:
                continue
            out[name] = _coerce(value, spec.properties[name], f"{label}.{name}")
        key = out.get(spec.key)
        if not isinstance(key, str) or not key.strip():
            raise SchemaError(f"{label} row has no {spec.key!r}")
        if key != key.strip() or "\n" in key:
            raise SchemaError(f"{label}.{spec.key} {key!r} has surrounding spaces or a line break")
        bad = id_unsafe(key)
        if bad is not None:
            raise SchemaError(
                f"{label}.{spec.key} {key!r} holds {char_name(bad)}: a key is an id agents read and copy "
                "back, so it holds no line break, tab, invisible character or '|'"
            )
        return out

    def check_edge(self, rel: str, from_label: str, to_label: str) -> None:
        spec = self.relationships.get(rel)
        if spec is None:
            raise SchemaError(f"Unknown relationship type {rel!r}.")
        if from_label not in spec.from_ or to_label not in spec.to:
            raise SchemaError(f"{rel} cannot go from {from_label} to {to_label}")


def fulltext_index(label: str, prop: str) -> str:
    return f"ft_{label}_{prop}"


def vector_index(label: str, prop: str | None) -> str:
    """The vector index over every embed property together (prop None), or over one of them."""
    return f"vec_{label}" if prop is None else f"vec_{label}_{prop}"


def vector_property(prop: str | None) -> str:
    return "_embedding" if prop is None else f"_emb_{prop}"


def _coerce(value: Any, kind: str, where: str) -> Any:
    if kind in TEXT_TYPES:
        if not isinstance(value, str):
            raise SchemaError(f"{where} must be text")
        return value
    if kind == "datetime":
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as e:
                raise SchemaError(f"{where} is not an ISO date and time: {value!r}") from e
        if not isinstance(value, datetime):
            raise SchemaError(f"{where} must be a date and time")
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    if kind == "bool":
        if not isinstance(value, bool):
            raise SchemaError(f"{where} must be true or false")
        return value
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise SchemaError(f"{where} must be a whole number")
        return value
    if kind == "float":
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise SchemaError(f"{where} must be a number")
        return float(value)
    raise SchemaError(f"{where} has an unknown type {kind!r}")  # pragma: no cover - Literal prevents it


def _plain(e: ValidationError) -> str:
    first = e.errors()[0]
    where = ".".join(str(p) for p in first["loc"] if p != "source")
    msg = str(first["msg"]).removeprefix("Value error, ")
    return f"{where}: {msg}" if where else msg
