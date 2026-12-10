"""``edgewise adopt <store.rl>``: make a Relate store that Edgewise did not build into one it can serve.

Adopt reads the store (its labels, each label's properties and their types, its relationship types and
the labels they join), picks a key for each label, and then writes, in this order:

    <stem>.before-adopt.rl    a copy of the file as it was, made before anything is written
    _id on each keyed node    the one property Edgewise reads a node by, "<Label>:<key>"; no property,
                              label or link the store already has is changed or removed
    indexes                   a uniqueness constraint on each label's ``_id`` and a keyword index on
                              each property the schema searches
    one EdgewiseMeta node     the schema adopt read, its digest and a new store id: the node that makes
                              the file an Edgewise store, written last
    <stem>.schema.toml        beside the store: the same schema, to read and to edit
    <stem>.starter.toml       beside the store: the starter scope (below)

A label is keyed when one of its properties is a string on every node, different on each, and holds no
character an id cannot hold; names like ``key``, ``id`` and ``name`` are tried first. A label that has no
such property, or whose nodes carry a second label, is left out of the schema: its nodes get no ``_id``,
and no scope can name them.

The starter scope grants the least that lets ``grant issue``, ``brief`` and ``serve`` work, and nothing
adopt cannot tell is public: each label's key and title properties only (no text bodies, no other
property), every relationship type between the labels it holds, and none of a label whose name reads as
private (``Secret``, ``Salary``, ``Credential`` and the like) or that has a node marked private
(``private = true``, ``visibility = "private"``, ``confidential = true``). It says so in its comments.

Adopt is idempotent: run again on the same data it writes nothing. Nodes added since are given their
``_id``; a schema that reads differently is written again under the same store id. ``--dry-run`` prints
the same report and writes nothing.
"""

from __future__ import annotations

import shutil
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import relate

from ._version import __version__
from .embed import HashEmbedder
from .schema import IDENT, META_LABEL, RESERVED_LABEL_PREFIX, RESERVED_TYPES, Schema, SchemaError
from .store import Store, StoreMeta
from .visible import id_unsafe

# Tried first, in this order, when more than one property could be a label's key.
KEY_NAMES = ("key", "id", "identifier", "slug", "handle", "code", "sha", "path", "number", "name", "email")
KEY_SUFFIXES = ("_key", "_id", "id", "key", "_code", "slug")
# The property a node is most easily told by, after its key: the starter scope shows it beside the key.
TITLE_NAMES = ("title", "name", "summary", "subject", "headline", "label", "display_name")
# A label whose name holds one of these words is left out of the starter scope.
PRIVATE_WORDS = (
    "secret", "private", "credential", "password", "passwd", "token", "apikey", "salary", "payroll",
    "ssn", "confidential", "internal", "personal", "medical", "health", "bank", "billing", "invoice",
)  # fmt: skip
# A node with one of these properties set so is marked private; its label stays out of the starter.
PRIVATE_FLAGS: Mapping[str, frozenset[object]] = {
    "private": frozenset({True, "true", "yes", "1"}),
    "confidential": frozenset({True, "true", "yes", "1"}),
    "secret": frozenset({True, "true", "yes", "1"}),
    "visibility": frozenset({"private", "internal", "secret", "confidential", "restricted"}),
}
TEXT_AT = 200  # a string property with a longer value, or a line break, is text (not shown by the starter)
BACKUP_SUFFIX = ".before-adopt.rl"
ID_PROP = "_id"
STAMP_BATCH = 20_000  # nodes given their _id per commit, far under Relate's commit cap
EMBEDDER = HashEmbedder(64)  # adopt writes no vectors; the store records an embedder that needs no download
STARTER_ID = "starter"


class AdoptError(ValueError):
    """The store cannot be adopted as it is; the message says why and what to do."""


@dataclass(frozen=True)
class LabelPlan:
    label: str
    nodes: int
    key: str | None  # None: left out of the schema
    properties: Mapping[str, str]  # name -> schema type, for the properties adopt could type
    skipped: Mapping[str, str]  # name -> why the schema does not list it
    title: tuple[str, ...] = ()
    why_out: str = ""  # why the label is not in the schema (key None)
    why_private: str = ""  # why the starter scope leaves it out (empty: the starter holds it)

    @property
    def search(self) -> tuple[str, ...]:
        return tuple(p for p, kind in self.properties.items() if kind in ("string", "text"))

    @property
    def in_starter(self) -> bool:
        return self.key is not None and not self.why_private


@dataclass(frozen=True)
class Plan:
    path: Path
    labels: tuple[LabelPlan, ...]
    links: Mapping[str, tuple[tuple[str, ...], tuple[str, ...]]]  # type -> (from labels, to labels)
    link_count: int
    dropped_links: Mapping[str, int]  # type -> links that touch a label outside the schema
    unstamped: int  # keyed nodes that have no _id yet
    meta: Mapping[str, Any] | None  # the EdgewiseMeta node already there, if any
    schema_text: str
    starter_text: str

    @property
    def schema(self) -> Schema:
        return Schema.from_toml(self.schema_text)

    @property
    def keyed(self) -> tuple[LabelPlan, ...]:
        return tuple(lp for lp in self.labels if lp.key is not None)

    @property
    def schema_file(self) -> Path:
        return self.path.with_name(f"{self.path.stem}.schema.toml")

    @property
    def starter_file(self) -> Path:
        return self.path.with_name(f"{self.path.stem}.{STARTER_ID}.toml")

    @property
    def backup(self) -> Path:
        return self.path.with_name(self.path.stem + BACKUP_SUFFIX)

    @property
    def schema_changed(self) -> bool:
        return self.meta is None or self.meta.get("schema_toml") != self.schema_text

    @property
    def writes_store(self) -> bool:
        """Whether adopt writes into the store itself (and so copies it first), not only the files."""
        return bool(self.unstamped) or self.schema_changed

    def files_to_write(self) -> list[Path]:
        out = []
        for path, text in ((self.schema_file, self.schema_text), (self.starter_file, self.starter_text)):
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                out.append(path)
        return out

    @property
    def nothing_to_do(self) -> bool:
        return not self.writes_store and not self.files_to_write()


@dataclass
class _Seen:
    nodes: int = 0
    multi: int = 0  # nodes that carry a second label
    kinds: dict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))
    values: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    dup: set[str] = field(default_factory=set)
    long: set[str] = field(default_factory=set)
    private: Counter[str] = field(default_factory=Counter)
    ids: Counter[str] = field(default_factory=Counter)  # _id values the nodes already hold


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "string"
    if isinstance(value, datetime):
        return "datetime" if value.tzinfo is not None else "local datetime"
    return type(value).__name__


def _private_flag(name: str, value: Any) -> bool:
    flags = PRIVATE_FLAGS.get(name.lower())
    return flags is not None and (value.lower() if isinstance(value, str) else value) in flags


def _private_name(label: str) -> str:
    """The first word of PRIVATE_WORDS the label's name holds (``PayrollRun``, ``api_token``), or "".
    A false alarm only keeps a label out of the starter scope, so a word inside a longer one counts."""
    squashed = label.lower().replace("_", "")
    return next((word for word in PRIVATE_WORDS if word in squashed), "")


def _edgewise_own(labels: Sequence[str]) -> bool:
    """A node Edgewise writes into a store it serves (its meta node, regions, facts, fences, notes)."""
    return any(label == META_LABEL or label.startswith(RESERVED_LABEL_PREFIX) for label in labels)


Links = list[tuple[str, tuple[str, ...], tuple[str, ...]]]


def _read(conn: relate.Connection) -> tuple[dict[str, _Seen], Links]:
    """Each label's nodes as adopt sees them, and each link as (type, from labels, to labels). Edgewise's
    own nodes, and every link that touches one, are not the store's data and are not read."""
    seen: dict[str, _Seen] = defaultdict(_Seen)
    for row in conn.execute("MATCH (n) RETURN labels(n) AS l, properties(n) AS p"):
        labels: list[str] = list(row["l"])
        if _edgewise_own(labels):
            continue
        props: dict[str, Any] = dict(row["p"])
        for label in labels:
            s = seen[label]
            s.nodes += 1
            if len(labels) > 1:
                s.multi += 1
            if isinstance(props.get(ID_PROP), str):
                s.ids[props[ID_PROP]] += 1
            for name, value in props.items():
                if name.startswith("_") or value is None:
                    continue
                kind = _kind(value)
                s.kinds[name][kind] += 1
                if kind == "string":
                    if value in s.values[name]:
                        s.dup.add(name)
                    s.values[name].add(value)
                    if len(value) > TEXT_AT or "\n" in value:
                        s.long.add(name)
                if _private_flag(name, value):
                    s.private[name] += 1
    links = [
        (str(r["t"]), tuple(r["f"]), tuple(r["to"]))
        for r in conn.execute("MATCH (a)-[r]->(b) RETURN type(r) AS t, labels(a) AS f, labels(b) AS to")
        if not _edgewise_own(r["f"]) and not _edgewise_own(r["to"])
    ]
    return seen, links


def _key_for(label: str, s: _Seen) -> tuple[str | None, str]:
    """The label's key, or None and why there is none."""
    if s.multi:
        return None, f"{s.multi:,} of its nodes carry a second label"
    candidates = [
        name
        for name, kinds in s.kinds.items()
        if set(kinds) == {"string"}
        and kinds["string"] == s.nodes
        and name not in s.dup
        and name not in s.long
        and IDENT.fullmatch(name)
        and all(v and id_unsafe(v) is None for v in s.values[name])
    ]
    if not candidates:
        return None, "no property is a string on every node, different on each"

    def rank(name: str) -> tuple[int, int, str]:
        low = name.lower()
        if low in KEY_NAMES:
            return (0, KEY_NAMES.index(low), name)
        if low.endswith(KEY_SUFFIXES):
            return (1, 0, name)
        return (2, 0, name)

    return min(candidates, key=rank), ""


def _plan_label(label: str, s: _Seen) -> LabelPlan:
    props: dict[str, str] = {}
    skipped: dict[str, str] = {}
    for name in sorted(s.kinds):
        kinds = s.kinds[name]
        if not IDENT.fullmatch(name):
            skipped[name] = "its name is not one Edgewise can index"
        elif set(kinds) <= {"int", "float"} and "float" in kinds:
            props[name] = "float"
        elif len(kinds) != 1:
            skipped[name] = "it holds values of more than one type (" + ", ".join(sorted(kinds)) + ")"
        else:
            kind = next(iter(kinds))
            if kind == "string":
                props[name] = "text" if name in s.long else "string"
            elif kind in ("int", "float", "bool", "datetime"):
                props[name] = kind
            else:
                skipped[name] = f"Edgewise has no {kind} property type"
    if not IDENT.fullmatch(label):
        return LabelPlan(label, s.nodes, None, props, skipped, why_out="the name is not one Edgewise can use")
    key, why = _key_for(label, s)
    if key is None:
        return LabelPlan(label, s.nodes, None, props, skipped, why_out=why)
    title_prop = next(
        (p for name in TITLE_NAMES for p in props if p.lower() == name and p != key and props[p] == "string"),
        None,
    )
    title = (key,) if title_prop is None else (key, title_prop)
    why_private = ""
    word = _private_name(label)
    if word:
        why_private = f"its name reads as private ({word!r})"
    elif s.private:
        name, count = s.private.most_common(1)[0]
        why_private = f"{count:,} of its nodes are marked private ({name})"
    return LabelPlan(label, s.nodes, key, props, skipped, title, why_private=why_private)


def _q(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _inline(items: Mapping[str, str] | Sequence[str]) -> str:
    if isinstance(items, Mapping):
        return "{ " + ", ".join(f"{k} = {_q(v)}" for k, v in items.items()) + " }"
    return "[" + ", ".join(_q(v) for v in items) + "]"


def schema_toml(
    name: str, labels: Sequence[LabelPlan], links: Mapping[str, tuple[Sequence[str], Sequence[str]]]
) -> str:
    lines = [
        f"# The schema `edgewise adopt` read from {name}: each label it keyed, the properties it could type,",
        '# and each relationship type between those labels. Nodes are read by their _id, "<Label>:<key>".',
        "# Adopt writes no vectors, so nothing is embedded; keyword search covers every string property.",
        "",
        "[store]",
        f"name = {_q(f'{name}, adopted')}",
        f"embedding_model = {_q(EMBEDDER.model_name)}",
        f"embedding_dimensions = {EMBEDDER.dimensions}",
        'analyzer = "english"',
    ]
    for lp in labels:
        if lp.key is None:
            continue
        lines += ["", f"# {lp.nodes:,} node{'' if lp.nodes == 1 else 's'}"]
        lines += [f"# not listed: {p} ({why})" for p, why in lp.skipped.items()]
        lines += [
            f"[labels.{lp.label}]",
            f"key = {_q(lp.key)}",
            f"properties = {_inline(dict(lp.properties))}",
            f"search = {_inline(lp.search)}",
            f"title = {_inline(lp.title)}",
        ]
    lines += ["", "[relationships]"]
    for rel, (froms, tos) in links.items():
        lines.append(f"{rel} = {{ from = {_inline(froms)}, to = {_inline(tos)} }}")
    return "\n".join(lines) + "\n"


def starter_toml(
    name: str, labels: Sequence[LabelPlan], links: Mapping[str, tuple[Sequence[str], Sequence[str]]]
) -> str:
    held = [lp for lp in labels if lp.in_starter]
    names = {lp.label for lp in held}
    rels = [r for r, (froms, tos) in links.items() if set(froms) & names and set(tos) & names]
    lines = [
        f"# The starter scope `edgewise adopt` wrote for {name}. It grants the least that lets",
        "# `grant issue`, `brief` and `serve` work, and assumes nothing private is public:",
        "#   * each label's key and title only: no text body and no other property is shown;",
        "#   * every relationship type between the labels it holds, in both directions;",
        "#   * no label whose name reads as private, and none with a node marked private.",
        "# It has no [region], so it reaches every node of its labels. Before you give it to anyone,",
        "# add the properties they need and, if some of these nodes are private, a [region] with an",
        "# exclude (docs/setup.md, edgewise adopt).",
    ]
    for lp in labels:
        if lp.key is not None and not lp.in_starter:
            lines.append(f"# left out: {lp.label}, {lp.why_private}")
        elif lp.key is None:
            lines.append(f"# not in the schema: {lp.label}, {lp.why_out}")
    lines += [
        "",
        f"id = {_q(STARTER_ID)}",
        f"description = {_q(f'The starter scope for {name}: keys and titles only.')}",
        f"labels = {_inline([lp.label for lp in held])}",
        "",
        "[relationships]",
        *(f"{r} = {_q('both')}" for r in rels),
        "",
        "[properties]",
        *(f"{lp.label} = {_inline(lp.title)}" for lp in held),
    ]
    return "\n".join(lines) + "\n"


def inspect(path: Path) -> Plan:
    """What adopt would write into ``path`` and beside it. Reads only."""
    if not path.is_file():
        raise AdoptError(f"{path}: no such store")
    try:
        conn = relate.connect(str(path), read_only=True)
    except relate.Error as e:
        raise AdoptError(f"{path}: cannot open it as a Relate store ({e})") from e
    try:
        metas = [dict(r["m"]) for r in conn.execute(f"MATCH (m:{META_LABEL}) RETURN m {{.*}} AS m")]
        if len(metas) > 1:
            raise AdoptError(f"{path} has {len(metas)} {META_LABEL} nodes; an Edgewise store has one")
        meta = metas[0] if metas else None
        if meta is not None and not meta.get("adopted"):
            raise AdoptError(
                f"{path} is already an Edgewise store (Edgewise built it); there is nothing to adopt"
            )
        if meta is None:
            own = conn.execute(
                f"MATCH (n) WHERE any(l IN labels(n) WHERE l STARTS WITH '{RESERVED_LABEL_PREFIX}') "
                "RETURN labels(n) AS l LIMIT 1"
            ).fetchall()
            if own:
                raise AdoptError(
                    f"{path} has {'/'.join(own[0]['l'])} nodes; Edgewise keeps labels that start with "
                    f"{RESERVED_LABEL_PREFIX} for itself, so rename that label before adopting the store"
                )
        seen, raw_links = _read(conn)
    finally:
        conn.close()
    if not seen:
        raise AdoptError(f"{path} holds no nodes; there is nothing to adopt")
    labels = tuple(_plan_label(label, seen[label]) for label in sorted(seen))
    keyed = {lp.label for lp in labels if lp.key is not None}
    froms: dict[str, set[str]] = defaultdict(set)
    tos: dict[str, set[str]] = defaultdict(set)
    dropped: Counter[str] = Counter()
    for rel, a, b in raw_links:
        if rel in RESERVED_TYPES:
            raise AdoptError(
                f"{path} has {rel} links; Edgewise keeps that relationship type for its regions, so it "
                "cannot adopt this store without renaming them"
            )
        if len(a) == 1 and len(b) == 1 and a[0] in keyed and b[0] in keyed and IDENT.fullmatch(rel):
            froms[rel].add(a[0])
            tos[rel].add(b[0])
        else:
            dropped[rel] += 1
    links = {rel: (tuple(sorted(froms[rel])), tuple(sorted(tos[rel]))) for rel in sorted(froms)}
    for lp in labels:
        s = seen[lp.label]
        if lp.key is None:
            continue
        clash = [i for i in s.ids if not i.startswith(f"{lp.label}:")]
        if clash:
            raise AdoptError(
                f"{path}: a {lp.label} node already has an _id property ({clash[0]!r}) that is not one "
                "adopt wrote; Edgewise reads nodes by _id, so rename that property first"
            )
    unstamped = sum(seen[lp.label].nodes - sum(seen[lp.label].ids.values()) for lp in labels if lp.key)
    name = path.name
    plan = Plan(
        path=path,
        labels=labels,
        links=links,
        link_count=len(raw_links),
        dropped_links=dict(dropped),
        unstamped=unstamped,
        meta=meta,
        schema_text=schema_toml(name, labels, links),
        starter_text=starter_toml(name, labels, links),
    )
    if not plan.keyed:
        raise AdoptError(
            f"{path}: no label has a key ({labels[0].label}: {labels[0].why_out}); nothing to adopt"
        )
    try:
        Schema.from_toml(plan.schema_text)
    except SchemaError as e:  # a bug in adopt, said plainly rather than written into the store
        raise AdoptError(f"{path}: the schema adopt read does not load ({e})") from e
    return plan


@dataclass(frozen=True)
class Written:
    backup: Path | None
    stamped: int
    meta: str  # "written", "rewritten" or "kept"
    files: tuple[Path, ...]
    store_id: str


def adopt(plan: Plan, *, backup: bool = True, log: Callable[[str], None] = lambda _line: None) -> Written:
    """Write what ``plan`` says, in order: the copy, each node's _id, the indexes, the meta node, the two
    files. A crash part way leaves a store a rerun finishes: the meta node, which makes it an Edgewise store,
    is written only after everything it describes."""
    path = plan.path
    copied: Path | None = None
    if backup and plan.writes_store and not plan.backup.exists():
        shutil.copy2(path, plan.backup)
        copied = plan.backup
        log(f"copied {path} to {plan.backup}")
    schema = plan.schema
    stamped = 0
    meta_state = "kept"
    store_id = str(plan.meta["store_id"]) if plan.meta else uuid.uuid4().hex
    if plan.writes_store:
        try:
            conn = relate.connect(str(path))
        except relate.Error as e:
            raise AdoptError(f"{path}: cannot open it to write ({e})") from e
        try:
            for lp in plan.keyed:
                while True:
                    rows = conn.execute(
                        f"MATCH (n:{lp.label}) WHERE n.{ID_PROP} IS NULL WITH n LIMIT {STAMP_BATCH} "
                        f"SET n.{ID_PROP} = $prefix + n.{lp.key} RETURN count(n) AS c",
                        {"prefix": f"{lp.label}:"},
                    ).fetchall()
                    done = int(rows[0]["c"]) if rows else 0
                    stamped += done
                    if done < STAMP_BATCH:
                        break
            if stamped:
                log(f"wrote _id on {stamped:,} nodes")
            meta = StoreMeta(
                store_id=store_id,
                schema_name=schema.store.name,
                schema_digest=schema.digest,
                embedding_model=EMBEDDER.model_name,
                embedding_dimensions=EMBEDDER.dimensions,
                created_at=str(plan.meta["created_at"]) if plan.meta else _now(),
                edgewise_version=__version__,
            )
            store = Store(conn, path, schema, meta, read_only=False)
            store.ensure_indexes()
            if plan.schema_changed:
                body = {
                    **meta.__dict__,
                    "schema_toml": plan.schema_text,
                    "adopted": True,
                    "adopted_at": _now(),
                }
                conn.execute(f"MATCH (m:{META_LABEL}) DETACH DELETE m")
                conn.execute(f"CREATE (m:{META_LABEL}) SET m = $meta", {"meta": body})
                meta_state = "rewritten" if plan.meta else "written"
                log(f"{meta_state} the {META_LABEL} node")
        finally:
            conn.close()
    files = []
    for target in plan.files_to_write():
        text = plan.schema_text if target == plan.schema_file else plan.starter_text
        target.write_text(text, encoding="utf-8")
        files.append(target)
        log(f"wrote {target}")
    return Written(copied, stamped, meta_state, tuple(files), store_id)


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()
